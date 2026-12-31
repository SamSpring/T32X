"""The paired Mac's live catalogue. No imported or duplicated conversation records."""

import os
import sqlite3
import threading
import time

from . import (
    catalogue,
    existing,
    native_runtime,
    original_view,
    selected,
    sharing,
)
from .guard import PRIVATE, Hold, persist, read, require
from .library_chat import Chat
from .session import Client

GRANT = PRIVATE / "library.json"
FOLDER = PRIVATE / "deliveries"
UNAVAILABLE = "This view is unavailable. Check the original in Codex."
PIN_ERROR = "Could not save this T3 project pin. Check the T32X connection."


def protected(path):
    s = path.lstat()
    require(
        path.resolve() == path and s.st_uid == os.getuid() and not s.st_mode & 0o077,
        UNAVAILABLE,
    )


def enabled(trial):
    if not os.path.lexists(GRANT):
        return None
    return Library(trial)


class Library:
    def __init__(self, trial, grant=GRANT, folder=FOLDER):
        self.cfg = trial.cfg
        self.pair = trial.pair
        self.trial = trial
        self.path = grant
        self.folder = folder
        protected(grant)
        protected(folder)
        self.grant = read(grant)
        self.binding = sharing.digest(read(selected.ACCESS))
        require(
            self.grant["mode"] == "desktop-user-existing-access"
            and self.grant["environment"] == self.cfg["environment"]
            and self.grant["marker"] == ""
            and self.grant["pairing"] == self.binding,
            UNAVAILABLE,
        )
        self.lock = threading.RLock()
        self.creation = threading.Lock()
        self.last = -100
        self.revision = 0
        self.sidebar = {}
        self.repositories = {}
        self.pin_path = grant.with_name("project-pins.json")
        try:
            self.pins = self.read_pins()
        except (Hold, OSError, ValueError):
            # A damaged preference must not hide any conversations. Do not
            # overwrite it when a new pin is requested.
            self.pins = {}
        self.chats = {}
        self.groups = {}
        self.entries = {}
        self.aliases = {}
        self.reverse = {}
        self.waiting = {}
        self.recover = set()
        for path in self.folder.glob("draft-*.json"):
            protected(path)
            rec = read(path)
            if rec.get("native") and rec.get("pairing") == self.binding:
                key = existing.identifier(rec["native"])
                self.alias(existing.identifier(path.stem[6:]), key)
                self.recover.add(key)

    def check_grant(self):
        self.trial.verify()
        protected(self.path)
        protected(self.folder)
        require(
            read(self.path) == self.grant
            and sharing.digest(read(selected.ACCESS)) == self.binding,
            UNAVAILABLE,
        )

    def verify(self):
        self.check_grant()
        require(native_runtime.linked(self.cfg), UNAVAILABLE)

    def authorize(self, peer, port, *, initial=False):
        require(
            selected.authorized_peer(peer, port),
            UNAVAILABLE,
        )
        if initial:
            self.check_grant()
        else:
            self.verify()

    def read_pins(self):
        if not os.path.lexists(self.pin_path):
            return {}
        protected(self.pin_path)
        saved = read(self.pin_path)
        require(
            isinstance(saved, dict)
            and saved.get("environment") == self.cfg["environment"]
            and saved.get("pairing") == self.binding
            and isinstance(saved.get("pins"), dict)
            and all(isinstance(v, str) for v in saved["pins"].values()),
            PIN_ERROR,
        )
        return saved["pins"]

    def sidebar_groups(self, groups):
        path = self.path.with_name("project-groups.json")
        if not os.path.lexists(path):
            return {}
        try:
            protected(path)
            config = read(path)
            if (
                config["pairing"] != self.binding
                or config["environment"] != self.cfg["environment"]
            ):
                return {}
            return catalogue.sidebar_groups(config, groups)
        except (
            Hold,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            sqlite3.Error,
        ):
            # If T3 or the optional display map changed, keep the originals visible.
            return {}

    def project(self, pid, group):
        identity = self.repositories.get((pid, group["root"], group["name"]))
        name, identity = self.sidebar.get(pid, (group["name"], identity))
        return {
            "id": pid,
            "title": name,
            "workspaceRoot": group["root"],
            "repositoryIdentity": identity,
            "defaultThreadEnvMode": None,
            "autoPull": False,
            "faviconPath": None,
            "projectIcon": None,
            "trackedFolders": [],
            "pinnedAt": self.pins.get(pid),
            "archivedAt": None,
            "createdAt": original_view.iso(0),
        }

    def pin(self, request, peer, port):
        require(
            set(request) == {"type", "commandId", "projectId", "pinned"}
            and request["type"] == "project.update"
            and type(request["pinned"]) is bool
            and isinstance(request["projectId"], str),
            "T32X supports pinning and unpinning projects only.",
        )
        existing.identifier(request["commandId"])
        pid = request["projectId"]
        key = self.cfg["nativeProject"] if pid == self.cfg["t3Project"] else pid
        self.authorize(peer, port)
        self.refresh()
        with self.lock:
            require(
                pid != self.cfg["nativeProject"] and key in self.groups, UNAVAILABLE
            )
            now = original_view.iso(time.time())
            try:
                require(self.read_pins() == self.pins, PIN_ERROR)
                if request["pinned"] != (pid in self.pins):
                    updated = self.pins.copy()
                    if request["pinned"]:
                        updated[pid] = now
                    else:
                        del updated[pid]
                    persist(
                        self.pin_path,
                        {
                            "environment": self.cfg["environment"],
                            "pairing": self.binding,
                            "pins": updated,
                        },
                    )
                    self.pins = updated
                    self.revision += 1
            except (OSError, ValueError) as exc:
                raise Hold(PIN_ERROR) from exc
            return dict(
                self.project(pid, self.groups[key]),
                updatedAt=now,
                defaultModelSelection=None,
                scripts=[],
                deletedAt=None,
            )

    def alias(self, draft, key):
        require(
            draft != key
            and draft not in self.entries
            and self.aliases.get(draft, key) == key
            and self.reverse.get(key, draft) == draft
            and not {draft, key} & {self.pair["native"], self.pair["t3"]},
            UNAVAILABLE,
        )
        self.aliases[draft] = key
        self.reverse[key] = draft

    def refresh(self, force=False):
        with self.lock:
            if not force and time.monotonic() - self.last < 3:
                return self.revision
            require(
                self.binding == sharing.digest(read(selected.ACCESS))
                and self.grant == read(self.path),
                UNAVAILABLE,
            )
            with Client(self.cfg) as c:
                groups, entries = catalogue.scan(c, self.cfg, self.pair)
                require(not set(self.aliases).intersection(entries), UNAVAILABLE)
                # A newly accepted message has no native preview until pickup.
                # Recover only that exact pending receipt, never an archived row.
                for key in self.recover | self.waiting.keys():
                    if key in entries:
                        self.waiting.pop(key, None)
                        continue
                    try:
                        path = self.folder / (key + ".json")
                        if not path.is_file():
                            continue
                        protected(path)
                        rec = read(path)
                        if rec.get("history") or not rec.get("pending", {}).get(
                            "queued"
                        ):
                            continue
                        require(
                            rec["pairing"] == self.binding and rec["native"] == key,
                            UNAVAILABLE,
                        )
                        ref = rec["created"]
                        t = c.call(
                            "thread/read", {"threadId": key, "includeTurns": False}
                        )["thread"]
                        require(
                            t["id"] == key
                            and (t["projectId"] or catalogue.LOOSE) == ref["project"]
                            and sharing.digest(t["name"]) == ref["title"]
                            and t["source"] == ref["source"]
                            and not t["preview"]
                            and key not in catalogue.imported(),
                            UNAVAILABLE,
                        )
                        row = catalogue.location(t, groups[ref["project"]], self.cfg)
                        catalogue.local_state(row)
                        catalogue.verify(c, row, self.cfg, new=True)
                        entries[key] = self.waiting[key] = row
                    except (Hold, ValueError, KeyError, OSError):
                        self.waiting.pop(key, None)
                self.recover.clear()
            sidebar = self.sidebar_groups(groups)
            if (
                groups != self.groups
                or entries != self.entries
                or sidebar != self.sidebar
            ):
                self.revision += 1
                self.sidebar = sidebar
                self.entries = entries
                self.groups = groups
            self.last = time.monotonic()
            return self.revision

    def row(self, key):
        with self.lock:
            row = self.entries.get(key)
            require(row, UNAVAILABLE)
            return row

    def chat(self, key):
        with self.lock:
            row = self.row(key)
            if key not in self.chats:
                self.chats[key] = Chat(self, row)
            return self.chats[key]

    def prepare_new(self, row, alias):
        with self.lock:
            key = row["native"]
            require(
                key not in self.chats
                and alias not in self.aliases
                and key not in self.entries,
                UNAVAILABLE,
            )
            chat = Chat(self, row)
            require(not chat.record, UNAVAILABLE)
            self.chats[key] = chat
            return chat

    def expose(self, row, alias):
        with self.lock:
            key = row["native"]
            self.alias(alias, key)
            self.waiting[key] = row
            self.entries = dict(self.entries, **{key: row})
            self.revision += 1

    def snapshot(self, view):
        """T3 supplies a draft ID when creating a chat. Keep its route on that
        same screen. There is just one native history and one sidebar row."""
        snap = view.snapshot()
        alias = self.reverse.get(view.key)
        if alias:
            p = snap["projection"]
            p["thread"]["id"] = alias
            p["thread"]["lineage"]["rootThreadId"] = alias
            p["runs"] = [dict(r, threadId=alias) for r in p["runs"]]
            for v in p["visibleTurnItems"]:
                v["sourceThreadId"] = alias
                v["item"]["threadId"] = alias
        return snap

    def shell(self, s):
        with self.lock:
            return self.fill(s)

    def fill(self, s):
        shell = s["snapshot"]
        table = s.get("ids")

        def enc(v):
            if table is None:
                return v
            if v not in table:
                table.append(v)
            return table.index(v)

        cfg = self.cfg
        projects = shell.setdefault("projects", [])
        for pid, g in self.groups.items():
            if pid == cfg["nativeProject"]:
                continue
            projects.append(
                dict(self.project(pid, g), id=enc(pid), hasCustomTitle=True)
            )
        if "threads" not in shell and "resolvedRepositoryIdentityRoots" in s:
            return self.revision
        threads = shell.setdefault("threads", [])
        for k, t in self.entries.items():
            model = {
                "instanceId": enc(cfg["instance"]),
                "model": enc(t["model"]),
                "options": [{"id": "reasoningEffort", "value": t["effort"]}],
            }
            threads.append(
                {
                    "id": self.reverse.get(k, k),
                    "projectId": enc(t["shell"]),
                    "title": t["title"],
                    "createdBy": "system",
                    "creationSource": "server",
                    "modelSelection": model,
                    "providerInstanceHistory": [model["instanceId"]],
                    "pullRequests": [],
                    "createdAt": original_view.iso(t["created"]),
                    "updatedAt": original_view.iso(t["updated"]),
                    "latestUserMessageAt": original_view.iso(t["recency"]),
                }
            )
        return self.revision
