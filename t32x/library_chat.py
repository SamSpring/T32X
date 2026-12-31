"""One view of a native thread. The only durable state here is a delivery receipt."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import catalogue, original_view, sharing, transcript
from . import desktop_delivery as delivery
from . import original_send as send
from .guard import Hold, gate, persist, read, require
from .session import Client

REVIEW = "Check this conversation in Codex. The link could not verify its latest reply."


class Chat:
    def __init__(self, library, row):
        self.library = library
        self.cfg = library.cfg
        self.key = row["native"]
        self.lock = threading.RLock()
        self.path = library.folder / (self.key + ".json")
        self.view = None
        self.version = None
        self.checkpoint = []
        self.active = False
        self.record = self.saved()
        self.last_read = 0
        self.older = {}

    def saved(self):
        if not os.path.lexists(self.path):
            return None
        st = self.path.lstat()
        require(
            self.path.is_file()
            and self.path.resolve() == self.path
            and st.st_uid == os.getuid()
            and not st.st_mode & 0o077
            and st.st_nlink == 1,
            REVIEW,
        )
        data = read(self.path)
        require(
            data["native"] == self.key and data["pairing"] == self.library.binding,
            REVIEW,
        )
        return data

    def save(self, rec):
        require(self.saved() == self.record, REVIEW)
        persist(self.path, rec, create=self.record is None)
        self.record = rec

    def initial(self):
        return {
            "pairing": self.library.binding,
            "native": self.key,
            "history": self.checkpoint,
            "receipts": [],
        }

    def row(self):
        return self.library.row(self.key)

    def pending(self):
        return (self.record or {}).get("pending")

    def check(self, row):
        require(self.record == self.saved() and self.key == row["native"], REVIEW)
        if self.view and self.pending():
            require(catalogue.scope(self.view.target) == catalogue.scope(row), REVIEW)

    def load(self, c, row, *, force):
        self.check(row)
        pending = self.pending()
        if force:
            self.library.verify()
        if pending and self.view and self.view.active:
            progress = send.progress(c, self.view, pending)
            if progress:
                self.view = progress
                return self.view
        catalogue.verify(
            c, row, self.cfg, new=bool(pending and not self.record["history"])
        )
        turns, texts, history, active, version = transcript.capture(
            c, self.key, older=self.older
        )
        prior = self.checkpoint
        require(history[: len(prior)] == prior, transcript.STALE)
        if self.record:
            updated = send.reconcile(self.record, history, turns, texts)
            if updated != self.record:
                self.save(updated)
            if (
                updated.get("created")
                and updated["receipts"]
                and "visibility" not in updated
            ):
                try:
                    status = catalogue.discovery(c, row, updated["created"])
                except (Hold, OSError, KeyError, ValueError):
                    status = {"checked": False, "phone": "unconfirmed"}
                self.save(dict(updated, visibility=status))
                if False in status.values():
                    print(
                        "New chat saved. Check its listing in regular Codex. Do not reimport.",
                        flush=True,
                    )
        pending = self.pending()
        view = original_view.Display(
            dict(row, runtime=delivery.access(row)), turns, texts, self.cfg["instance"]
        )
        if pending:
            require(pending.get("queued"), send.WAIT)
            if self.view and self.view.active:
                return self.view
            # After restarting only the same acknowledged user input may
            # supply a transient bubble. Never persist a second copy of it.
            queue = delivery.dq.waiting(c, self.key)
            if len(queue) == 1 and queue[0].get("id") == pending["queued"]:
                require(
                    queue[0]["clientUserMessageId"] == pending["message"], send.WAIT
                )
                text = queue[0]["input"][0]["text"]
                require(queue[0]["input"] == send.plain_input(text), send.WAIT)
            elif active:
                user = next(
                    (u for u in active["items"] if u["type"] == "userMessage"), None
                )
                require(user and user.get("clientId") == pending["message"], send.WAIT)
                text = original_view.body(user)
            else:
                raise Hold(send.WAIT)
            view = view.accepted(pending, text, pending["at"])
            if active and active.get("startedAt"):
                view = view.started(active)
        self.checkpoint = history
        self.active = active is not None
        self.version = version
        self.view = view
        self.last_read = time.monotonic()
        return view

    def current(self, *, force=False):
        with self.lock:
            row = self.row()
            if not force and self.view:
                version = transcript.revision(self.key)
                if self.active and version[0] and version[0] == self.version[0]:
                    return self.view
                if self.version == version and (
                    not self.pending() or time.monotonic() - self.last_read < 1
                ):
                    return self.view
            with Client(self.cfg) as c:
                self.last_read = time.monotonic()
                return self.load(c, row, force=force)

    def match(self, msg):
        from .native_link import typed_message

        text = typed_message(msg, self.key)
        if (
            not self.view
            or msg.get("modelSelection") != self.view.model
            or not self.record
        ):
            return False
        pending = self.pending()
        if (
            pending
            and pending.get("queued")
            and pending["prior"] == sharing.digest(self.record["history"])
        ) and (pending["command"], pending["message"], pending["body"]) == (
            msg["commandId"],
            msg["messageId"],
            sharing.digest(text),
        ):
            return True
        return any(
            r["command"] == msg["commandId"]
            and r["message"] == msg["messageId"]
            and any(
                t["client"] == r["message"]
                and t["turn"] == r["turn"]
                and t["user"]
                and t["text"] == text
                for t in self.view.texts
            )
            for r in self.record["receipts"]
        )

    def replay(self, msg, peer, port):
        with self.lock:
            self.library.authorize(peer, port)
            self.check(self.row())
            if self.match(msg):
                return self.view.cursor
            return None

    def send(self, msg, sequence, peer, port, trial):
        from .native_link import typed_message

        text = typed_message(msg, self.key)
        with self.lock, gate(), Client(self.cfg) as c:
            self.library.authorize(peer, port, initial=True)
            row = self.row()
            self.check(row)
            if self.match(msg):
                return self.view.cursor
            require(not self.pending(), send.WAIT)
            require(
                self.view
                and self.view.sequence == sequence
                and not self.view.active
                and catalogue.scope(self.view.target) == catalogue.scope(row),
                REVIEW,
            )
            require(
                msg.get("modelSelection") == self.view.model,
                "Use this chat’s current Codex model and effort.",
            )
            require(
                msg["messageId"] != msg["commandId"]
                and not any(t["client"] == msg["messageId"] for t in self.view.texts)
                and all(
                    r["command"] != msg["commandId"]
                    and r["message"] != msg["messageId"]
                    for r in (self.record or {}).get("receipts", [])
                ),
                send.WAIT,
            )
            with ThreadPoolExecutor(max_workers=1) as pool:
                proof = pool.submit(delivery.owner, self.key)
                state = catalogue.local_state(row)
                require(
                    delivery.access(row) == self.view.target.get("runtime"),
                    catalogue.CHANGED,
                )
                require(
                    os.path.isdir(row["cwd"]),
                    "The chat folder is unavailable. Check it in Codex.",
                )
                delivery.idle(c, row)
                require(
                    self.version == transcript.revision(self.key) and not self.active,
                    delivery.BUSY,
                )
                catalogue.verify(c, row, self.cfg)
                before = proof.result()
            self.library.authorize(peer, port)
            require(self.version == transcript.revision(self.key), REVIEW)
            record = self.record or self.initial()
            require(record["history"] == self.checkpoint, REVIEW)
            pending = delivery.queue(c, row, msg, record, self.save, before, state)
            self.view = self.view.accepted(pending, text, pending["at"])
            self.last_read = time.monotonic()
        delivery.notify(self.key, pending)
        return self.view.cursor
