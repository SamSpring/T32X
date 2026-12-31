"""Materialize the selected Codex text in memory. No T3 history or provider writes."""

import json
from collections import defaultdict
from copy import copy
from datetime import UTC, datetime

from . import existing
from .guard import CODEX, database, require
from .sharing import digest

MOVED = "History changed. Check the original in Codex before continuing."


def iso(value):
    return (
        datetime.fromtimestamp(value, UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def visible(item):
    return item["type"] == "userMessage" or (
        item["type"] == "agentMessage" and item["phase"] == "final_answer"
    )


def body(item):
    if item["type"] == "agentMessage":
        return item["text"]
    parts = []
    for part in item["content"]:
        kind = part["type"]
        if kind == "text":
            parts.append(part["text"])
        elif kind in ("image", "localImage", "imageRef", "imageReference"):
            parts.append("[Image in Codex]")
        else:
            raise existing.Hold("Open Codex to review this message type.")
    return "\n".join(parts)


def indexed_prefix(target, turns, home):
    """A split rollout can have a superseded tail still present in the index."""
    key = target["native"]
    base = target["base"]
    rows = defaultdict(list)
    with database(home / "thread_history_1.sqlite") as db:
        records = list(
            db.execute(
                "select turn_id,status,rollout_ordinal,rollout_end_ordinal,"
                "rollout_byte_offset,rollout_end_byte_offset from thread_turns "
                "where thread_id=? order by rollout_ordinal",
                (key,),
            )
        )
        if base is not None:
            require(base["thread_id"] == key, MOVED)
            end, size = base["end_ordinal_exclusive"], base["end_byte_offset"]
            require(end >= 0 and size >= 0, MOVED)
            require(
                all(
                    (r["rollout_ordinal"] < end) == (r["rollout_byte_offset"] < size)
                    for r in records
                ),
                MOVED,
            )
            records = [r for r in records if r["rollout_ordinal"] < end]
            require(
                all(
                    r["rollout_end_ordinal"] < end
                    and r["rollout_end_byte_offset"] <= size
                    for r in records
                ),
                MOVED,
            )
        require(len(records) <= len(turns), MOVED)
        require(
            [(r["turn_id"], r["status"]) for r in records]
            == [(t["id"], t["status"]) for t in turns[: len(records)]],
            MOVED,
        )
        valid = {r["turn_id"] for r in records}
        for row in db.execute(
            "select turn_id,item_id,item_json from thread_items where thread_id=? "
            "and (item_type='userMessage' or (item_type='agentMessage' "
            "and json_extract(item_json,'$.phase')='final_answer')) order by rollout_ordinal",
            (key,),
        ):
            if row["turn_id"] in valid:
                item = json.loads(row["item_json"])
                require(item["id"] == row["item_id"] and visible(item), MOVED)
                rows[row["turn_id"]].append(item)
    return len(records), rows


def turn_text(client, key, turn):
    items = []
    for record in existing.pages(
        client,
        "thread/items/list",
        {
            "threadId": key,
            "turnId": turn["id"],
            "limit": 60,
            "sortDirection": "asc",
            "deferImages": True,
            "deferOutput": {"commandExecution": True, "mcpToolCall": True},
        },
    ):
        require(record["turnId"] == turn["id"], MOVED)
        if visible(record["item"]):
            items.append(record["item"])
    return items


def messages(client, target, turns, *, home=CODEX):
    """Verify summary anchors but retain additional user messages and final replies."""
    prefix, rows = indexed_prefix(target, turns, home)
    seen = set()
    result = []
    for index, turn in enumerate(turns):
        items = (
            rows[turn["id"]]
            if index < prefix
            else turn_text(client, target["native"], turn)
        )
        anchors = {i["id"]: i for i in turn["items"] if visible(i)}
        for item in items:
            uid = item["id"]
            require(uid and uid not in seen, MOVED)
            seen.add(uid)
            text = body(item)
            if uid in anchors:
                expected = anchors.pop(uid)
                require(
                    item["type"] == expected["type"] and body(expected) == text, MOVED
                )
            require(isinstance(text, str), MOVED)
            if not text.strip():
                continue
            user = item["type"] == "userMessage"
            result.append(
                {
                    "id": uid,
                    "turn": turn["id"],
                    "user": user,
                    "text": text,
                    "time": turn["startedAt"] if user else turn["completedAt"],
                    "state": turn["status"],
                    "client": item.get("clientId"),
                }
            )
        require(not anchors, MOVED)
    require(result and result[-1]["turn"] == turns[-1]["id"], MOVED)
    return result


def checkpoint(turns, texts):
    by_turn = defaultdict(list)
    for item in texts:
        by_turn[item["turn"]].append(item)
    return [
        digest(
            [t["id"], t["status"], t["startedAt"], t["completedAt"], by_turn[t["id"]]]
        )
        for t in turns
    ]


class Display:
    """A routing entry in the paired Mac window, never a second stored thread."""

    def __init__(self, target, turns, texts, instance):
        self.target = target
        self.key = target["native"]
        self.project = target.get("shell", target["project"])
        self.first = iso(turns[0]["startedAt"] if turns else target["created"])
        self.last = iso(turns[-1]["completedAt"] if turns else target["updated"])
        self.sequence = len(turns)
        self.active = None
        self.texts = texts
        self.instance = instance
        self.model = {
            "instanceId": instance,
            "model": target["model"],
            "options": [{"id": "reasoningEffort", "value": target["effort"]}],
        }
        # T3 compares the latest run before and after a dispatch. Dropping
        # the run when the reply arrives makes the composer busy again.
        self.completed = None
        if not turns:
            return
        last = turns[-1]
        user = next(
            (t for t in reversed(texts) if t["turn"] == last["id"] and t["user"]), None
        )
        if user and user["client"] and last["status"] == "completed":
            self.completed = self.run(
                last["id"],
                user["client"],
                self.sequence,
                iso(last["startedAt"]),
                started=iso(last["startedAt"]),
                completed=self.last,
            )

    def run(self, key, uid, ordinal, requested, *, started=None, completed=None):
        return {
            "id": key,
            "threadId": self.key,
            "ordinal": ordinal,
            "providerInstanceId": self.instance,
            "modelSelection": self.model,
            "providerThreadId": None,
            "userMessageId": uid,
            "rootNodeId": None,
            "activeAttemptId": None,
            "status": "completed" if completed else "starting",
            "queuePosition": None,
            "requestedAt": requested,
            "startedAt": started,
            "completedAt": completed,
            "checkpointId": None,
            "contextHandoffId": None,
        }

    @property
    def cursor(self):
        # One committed turn can have two intermediate UI updates. A cursor
        # advances even when the number of completed turns has not changed.
        stage = (
            0 if not self.active else 1 if self.active["status"] == "starting" else 2
        )
        return 3 * self.sequence + stage

    def accepted(self, pending, text, now):
        """Present only text acknowledged by Codex. No fabricated native item or reply."""
        require(
            not self.active and pending["queued"] and pending["body"] == digest(text),
            MOVED,
        )
        v = copy(self)
        v.last = iso(now)
        uid = pending["message"]
        v.active = self.run(pending["queued"], uid, self.sequence + 1, v.last)
        v.texts = [
            *self.texts,
            {
                "id": uid,
                "client": uid,
                "time": now,
                "text": text,
                "user": True,
                "turn": pending["queued"],
            },
        ]
        return v

    def started(self, turn):
        v = copy(self)
        v.active = dict(self.active, status="running", startedAt=iso(turn["startedAt"]))
        return v

    def thread(self):
        return {
            "createdBy": "system",
            "creationSource": "server",
            "id": self.key,
            "projectId": self.project,
            "title": self.target["title"],
            "providerInstanceId": self.instance,
            "modelSelection": self.model,
            "runtimeMode": self.target.get("runtime", "full-access"),
            "interactionMode": "default",
            "branch": None,
            "worktreePath": None,
            "pullRequests": [],
            "activeProviderThreadId": None,
            "forkedFrom": None,
            "createdAt": self.first,
            "updatedAt": self.last,
            "archivedAt": None,
            "settledOverride": None,
            "settledAt": None,
            "snoozedUntil": None,
            "snoozedAt": None,
            "lastVisitedAt": None,
            "opens": None,
            "deletedAt": None,
            "lineage": {
                "parentThreadId": None,
                "relationshipToParent": None,
                "rootThreadId": self.key,
            },
        }

    def add_to_shell(self, value):
        shell = value["snapshot"]
        ids = value.get("ids")

        def encode(v):
            if ids is None:
                return v
            if v not in ids:
                ids.append(v)
            return ids.index(v)

        def decode(v):
            return ids[v] if ids is not None and type(v) is int else v

        require(
            not any(decode(p["id"]) == self.project for p in shell["projects"]), MOVED
        )
        shell["projects"].append(
            {
                "id": encode(self.project),
                "title": self.target["name"],
                "hasCustomTitle": True,
                "workspaceRoot": self.target["root"],
                "repositoryIdentity": None,
                "defaultThreadEnvMode": None,
                "autoPull": False,
                "faviconPath": None,
                "projectIcon": None,
                "trackedFolders": [],
                "pinnedAt": None,
                "archivedAt": None,
                "createdAt": self.first,
            }
        )
        if "threads" in shell:
            require(
                not any(decode(t["id"]) == self.key for t in shell["threads"]), MOVED
            )
            shell["threads"].append(
                {
                    "id": self.key,
                    "projectId": encode(self.project),
                    "title": self.target["title"],
                    "createdBy": "system",
                    "creationSource": "server",
                    "modelSelection": dict(
                        self.model,
                        instanceId=encode(self.instance),
                        model=encode(self.target["model"]),
                    ),
                    "providerInstanceHistory": [encode(self.instance)],
                    "pullRequests": [],
                    "itemCount": len(self.texts),
                    "createdAt": self.first,
                    "updatedAt": self.last,
                    "latestUserMessageAt": iso(
                        next(t["time"] for t in reversed(self.texts) if t["user"])
                    ),
                }
            )

    def snapshot(self):
        items = []
        for pos, row in enumerate(self.texts):
            stamp = iso(row["time"])
            uid = row["id"]
            item = {
                "id": uid,
                "threadId": self.key,
                "runId": row["turn"],
                "nodeId": uid,
                "providerThreadId": None,
                "providerTurnId": row["turn"],
                "nativeItemRef": {
                    "driver": "codex",
                    "strength": "strong",
                    "nativeId": uid,
                },
                "parentItemId": None,
                "ordinal": pos + 1,
                "status": "completed",
                "title": None,
                "startedAt": stamp,
                "completedAt": stamp,
                "updatedAt": stamp,
                "messageId": row["client"] or uid,
                "text": row["text"],
            }
            if row["user"]:
                item.update(
                    type="user_message",
                    createdBy="user",
                    creationSource="provider",
                    inputIntent="turn_start",
                    attachments=[],
                )
                if self.active and pos == len(self.texts) - 1:
                    item.update(
                        nativeItemRef=None,
                        providerTurnId=None,
                        nodeId=None,
                        creationSource="web",
                    )
            else:
                item.update(
                    type="assistant_message", phase="final_answer", streaming=False
                )
            items.append(
                {
                    "sourceItemId": uid,
                    "sourceThreadId": self.key,
                    "visibility": "inherited",
                    "position": pos,
                    "item": item,
                }
            )
        latest = self.active or self.completed
        projection = {
            "thread": self.thread(),
            "runs": [latest] if latest else [],
            "attempts": [],
            "nodes": [],
            "subagents": [],
            "providerSessions": [],
            "providerThreads": [],
            "providerTurns": [],
            "runtimeRequests": [],
            "messages": [],
            "plans": [],
            "turnItems": [],
            "checkpointScopes": [],
            "checkpoints": [],
            "contextHandoffs": [],
            "contextTransfers": [],
            "visibleTurnItems": items,
            "updatedAt": self.last,
        }
        return {
            "kind": "snapshot",
            "snapshotSequence": self.cursor,
            "projection": projection,
            "historyCursor": None,
            "hasMoreHistory": False,
            "latestLocalTurnOrdinal": 0,
        }
