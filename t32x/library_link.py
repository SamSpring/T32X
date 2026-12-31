"""Multiplex independent T3 views over one authenticated, signed Mac connection."""

import asyncio
import os
import sqlite3
from copy import deepcopy

from websockets.exceptions import WebSocketException

from . import library, new_chat
from . import native_link as link
from .guard import PRIVATE, Hold, persist, require

LAUNCH = "orchestration.launchThread"
PROJECT = "projects.mutate"


class Feed(link.Connection):
    def __init__(self, parent, chat):
        super().__init__(
            parent.trial,
            parent.client,
            parent.upstream,
            selected=chat,
            peer=parent.peer,
        )
        self.lock = parent.lock
        self.library = parent.library
        self.live = set()

    def projection(self, view):
        return self.library.snapshot(view)

    async def display(self, rid, view, *, initial):
        if rid in self.live:
            await super().display(rid, view, initial=initial)


class LibraryConnection(link.Connection):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.library = self.trial.library
        self.feeds = {}
        self.subscribers = {}
        self.shells = {}
        self.folder_update = False
        self.reported = None

    async def run(self):
        if not hasattr(self.trial, "menu_clients"):
            self.trial.menu_clients = set()
        try:
            await super().run()
        finally:
            self.trial.menu_clients.discard(self)

    def report(self, snapshot, *, initial):
        # Count only the prepared initial list and subsequent refreshes sent
        # to the paired socket. This is separate from desktop UI verification.
        counts = (len(snapshot["projects"]), len(snapshot["threads"]))
        if (
            counts == self.reported
            or getattr(self.library, "path", None) != library.GRANT
        ):
            return
        if hasattr(self.trial, "menu_clients"):
            self.trial.menu_clients.add(self)
        self.reported = counts
        try:
            persist(
                PRIVATE / "library-sidebar.json",
                {
                    "pid": os.getpid(),
                    "groups": counts[0],
                    "rows": counts[1],
                    "initial": initial,
                    "folderUpdate": self.folder_update,
                },
            )
        except OSError:
            pass

    def background(self, q):
        if super().background(q):
            return True
        if q.get("_tag") != "Request":
            return False
        payload = q.get("payload")
        if not isinstance(payload, dict):
            return False
        return q["tag"] in (LAUNCH, PROJECT) or (
            payload.get("threadId") is not None
            and q["tag"] in (link.SUB, link.DISPATCH)
        )

    def render_shell(self, snapshot):
        return self.library.shell(snapshot)

    async def add_shell(self, request_id, s):
        # The desktop can follow the complete list with a folder-identity
        # update. T3 applies that update only to existing projects. Keeping
        # it as the next refresh's base silently loses all thread changes.
        if "resolvedRepositoryIdentityRoots" in s:
            self.folder_update = True
            return
        await asyncio.to_thread(self.library.refresh)
        saved = deepcopy(s)
        version = self.render_shell(s)
        self.shells[request_id] = (saved, version)
        self.report(s["snapshot"], initial=True)

    async def refresh_shell(self):
        if not self.shells:
            return
        await self.publish_shell(await asyncio.to_thread(self.library.refresh))

    async def publish_shell(self, version):
        async with self.lock:
            for rid, (saved, old) in list(self.shells.items()):
                if old == version:
                    continue
                s = deepcopy(saved)
                latest = self.render_shell(s)
                # Always regenerate from the original server snapshot. Never
                # append to the previously augmented sidebar.
                saved["snapshot"]["snapshotSequence"] += latest - old
                s["snapshot"]["snapshotSequence"] = saved["snapshot"][
                    "snapshotSequence"
                ]
                await link.emit(
                    self.client, {"_tag": "Chunk", "requestId": rid, "values": [s]}
                )
                self.shells[rid] = (saved, latest)
                self.report(s["snapshot"], initial=False)

    async def launch(self, p, rid):
        task = asyncio.create_task(
            asyncio.to_thread(new_chat.launch, self.library, p, self.peer, link.PORT)
        )
        self.trial.deliveries.add(task)

        def finish(t):
            self.trial.deliveries.discard(t)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(finish)
        try:
            view = await asyncio.shield(task)
        except (Hold, ValueError, TypeError, KeyError):
            raise
        except Exception as exc:
            raise Hold(new_chat.UNCERTAIN) from exc
        projection = self.library.snapshot(view)["projection"]
        value = {
            "threadId": projection["thread"]["id"],
            "projection": projection,
            "resumed": False,
            "sequence": view.cursor,
        }
        async with self.lock:
            await link.emit(
                self.client,
                {
                    "_tag": "Exit",
                    "requestId": rid,
                    "exit": {"_tag": "Success", "value": value},
                },
            )
        return True

    async def outgoing(self, q):
        if q["_tag"] in ("Interrupt", "Ack"):
            rid = q["requestId"]
            if q["_tag"] == "Interrupt":
                self.shells.pop(rid, None)
            feed = self.subscribers.get(rid)
            if feed:
                if q["_tag"] == "Interrupt":
                    self.subscribers.pop(rid, None)
                    feed.live.discard(rid)
                    feed.readers.pop(rid, None)
                    feed.shown.pop(rid, None)
                return True
        p = q.get("payload")
        if q["_tag"] != "Request" or not isinstance(p, dict):
            return await super().outgoing(q)
        tag = q["tag"]
        if tag == PROJECT:
            try:
                value = await asyncio.to_thread(
                    self.library.pin, p, self.peer, link.PORT
                )
            except (OSError, sqlite3.Error) as exc:
                raise Hold(library.PIN_ERROR) from exc
            async with self.lock:
                await link.emit(
                    self.client,
                    {
                        "_tag": "Exit",
                        "requestId": q["id"],
                        "exit": {"_tag": "Success", "value": value},
                    },
                )
            await self.publish_shell(self.library.revision)
            return True
        if tag == LAUNCH:
            return await self.launch(p, q["id"])
        key = p.get("threadId")
        if key is None:
            return await super().outgoing(q)
        key = self.library.aliases.get(key, key)
        require(tag in (link.SUB, link.DISPATCH), "Use Codex for that action.")
        if key not in self.library.entries:
            await asyncio.to_thread(self.library.refresh)
        require(key in self.library.entries, library.UNAVAILABLE)
        feed = self.feeds.get(key)
        if feed is None:
            feed = Feed(self, self.library.chat(key))
            self.feeds[key] = feed
        rid = q["id"]
        if tag == link.SUB:
            require(rid not in self.subscribers, library.UNAVAILABLE)
            feed.live.add(rid)
            self.subscribers[rid] = feed
            try:
                return await feed.original(tag, p, rid)
            except BaseException:
                self.subscribers.pop(rid, None)
                feed.live.discard(rid)
                raise
        if p.get("type") == "thread.visit":
            # An opening click can precede the history subscription.
            await self.confirm(rid, max(feed.shown.values(), default=0))
            return True
        return await feed.original(tag, type(p)(p, threadId=key), rid)

    async def watch_library(self):
        while True:
            try:
                await self.refresh_shell()
                await asyncio.gather(
                    *(f.publish() for f in list(self.feeds.values()) if f.readers)
                )
            except (
                Hold,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
                WebSocketException,
            ):
                if self.client.closed:
                    return
            await asyncio.sleep(0.45 if self.subscribers else 1)

    async def update(self):
        # A failed watcher must not leave the UI claiming to be connected
        # indefinitely. Let the transport reconnect both subscriptions.
        async with asyncio.TaskGroup() as group:
            group.create_task(self.watch_library())
            await super().update()
