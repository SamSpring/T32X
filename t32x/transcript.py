"""Read a paginated native transcript, retaining extra user messages and final replies."""

import json

from . import existing
from . import original_view as view
from .guard import CODEX, Hold, database, require

STALE = "The history changed. Check this chat in Codex before sending."


def revision(key, home=CODEX):
    with database(home / "thread_history_1.sqlite") as db:
        row = db.execute(
            "select turn_id,status,rollout_ordinal,rollout_end_ordinal from thread_turns "
            "where thread_id=? order by rollout_ordinal desc limit 1",
            (key,),
        ).fetchone()
        stamp = db.execute(
            "select items_revision,items_revision_byte_offset from thread_history_projection_state where thread_id=?",
            (key,),
        ).fetchone()
        return (tuple(row) if row else (), tuple(stamp) if stamp else ())


def running(version):
    latest = version[0]
    return latest[0] if latest and latest[1] == "inProgress" else None


def completed(client, key, *, writer_turn=None):
    # Do not expose partially written output. The desktop can move on while
    # the other app is reading. Only a stable, completed prefix is sendable.
    turns = list(
        existing.pages(
            client,
            "thread/turns/list",
            {
                "threadId": key,
                "limit": 40,
                "sortDirection": "asc",
                "itemsView": "summary",
                "deferImages": True,
            },
        )
    )
    require(len({t["id"] for t in turns}) == len(turns), STALE)
    # An unloaded reader can label the desktop's own live turn "interrupted".
    # Do not save that transient state as a completed history fingerprint.
    if writer_turn:
        require(turns and turns[-1]["id"] == writer_turn, STALE)
    active = (
        turns.pop()
        if turns and (writer_turn or turns[-1]["status"] == "inProgress")
        else None
    )
    for t in turns:
        require(
            t["status"] in ("completed", "failed", "interrupted")
            and t["itemsView"] == "summary",
            STALE,
        )
        t["startedAt"] = t.get("startedAt") or t.get("completedAt")
        t["completedAt"] = t.get("completedAt") or t["startedAt"]
        require(t["startedAt"] is not None, STALE)
    return turns, active


def text_items(c, key, turns, home=CODEX, *, older=None):
    if not turns:
        return []
    indexed = {}
    # Some older rollouts are entirely in the native paginated store. Match
    # visible IDs to the live API and ignore obsolete branches of a rollout.
    wanted = {t["id"] for t in turns}
    with database(home / "thread_history_1.sqlite") as db:
        for t, raw in db.execute(
            "select turn_id,item_json from thread_items where thread_id=? "
            "and (item_type='userMessage' or (item_type='agentMessage' and "
            "json_extract(item_json,'$.phase')='final_answer')) order by rollout_ordinal",
            (key,),
        ):
            if t in wanted:
                indexed.setdefault(t, []).append(json.loads(raw))
    result = []
    seen = set()
    for turn in turns:
        tid = turn["id"]
        anchors = {i["id"]: i for i in turn["items"] if view.visible(i)}
        items = indexed.get(tid, [])
        if not items or not anchors.keys() <= {i["id"] for i in items}:
            # Older paginated chats can have a long, immutable rollover
            # prefix. Reuse only text anchored to that exact summary.
            if older is not None and tid in older and older[tid][0] == turn:
                items = older[tid][1]
            else:
                items = view.turn_text(c, key, turn)
                if older is not None:
                    older[tid] = (turn, items)
        for i in items:
            uid = i["id"]
            require(uid and uid not in seen and view.visible(i), STALE)
            seen.add(uid)
            text = view.body(i)
            if uid in anchors:
                a = anchors.pop(uid)
                require(a["type"] == i["type"] and view.body(a) == text, STALE)
            if not text.strip():
                continue
            user = i["type"] == "userMessage"
            result.append(
                {
                    "id": uid,
                    "turn": tid,
                    "user": user,
                    "client": i.get("clientId"),
                    "time": turn["startedAt"] if user else turn["completedAt"],
                    "state": turn["status"],
                    "text": text,
                }
            )
        require(not anchors, STALE)
    return result


def capture(c, key, *, older=None):
    before = revision(key)
    turns, active = completed(c, key, writer_turn=running(before))
    texts = text_items(c, key, turns, older=older)
    after = revision(key)
    if before != after and (not active or running(after) != active["id"]):
        raise Hold(STALE)
    return turns, texts, view.checkpoint(turns, texts), active, after
