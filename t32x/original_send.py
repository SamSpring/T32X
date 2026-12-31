from . import desktop_queue, original_view, sharing
from .guard import require

WAIT = "Check the last message in Codex. Do not resend it."


CHANGED = "The chat, project, model or access changed. Review the original in Codex."


def progress(client, view, pending):
    """Keep a verified delivery visible across queue pickup and socket changes."""
    require(
        view.active
        and pending.get("queued") == view.active["id"]
        and pending["message"] == view.active["userMessageId"]
        and sharing.digest(view.texts[-1]["text"]) == pending["body"],
        WAIT,
    )
    queued = desktop_queue.waiting(client, view.key)
    if queued:
        require(
            len(queued) == 1
            and queued[0].get("id") == pending["queued"]
            and queued[0].get("clientUserMessageId") == pending["message"]
            and queued[0].get("input") == plain_input(view.texts[-1]["text"]),
            WAIT,
        )
        return view
    last = client.call(
        "thread/turns/list",
        {
            "threadId": view.key,
            "itemsView": "summary",
            "limit": 1,
            "sortDirection": "desc",
            "deferImages": True,
        },
    )["data"]
    require(len(last) == 1, WAIT)
    turn = last[0]
    if turn["status"] != "inProgress":
        if turn["status"] != "interrupted":
            return None
        from . import transcript

        if transcript.running(transcript.revision(view.key)) != turn["id"]:
            return None
    user = next((i for i in turn["items"] if i["type"] == "userMessage"), None)
    if not user:
        return view
    require(
        user.get("clientId") == pending["message"]
        and original_view.body(user) == view.texts[-1]["text"],
        WAIT,
    )
    return view.started(turn) if turn.get("startedAt") else view


def plain_input(text):
    return [{"type": "text", "text": text, "text_elements": []}]


def reconcile(record, history, turns, texts):
    """A confirmed queue entry must be the next native turn, with the same ID and text."""
    prior = record["history"]
    require(history[: len(prior)] == prior, CHANGED)
    if history == prior:
        return record
    updated = dict(record, history=history)
    if "pending" not in record:
        return updated
    pending = updated.pop("pending")
    require(pending.get("queued") and pending["prior"] == sharing.digest(prior), WAIT)
    turn = turns[len(prior)]
    items = [t for t in texts if t["turn"] == turn["id"]]
    require(
        turn["status"] == "completed"
        and len(items) >= 2
        and items[0]["user"]
        and items[0]["client"] == pending["message"]
        and sharing.digest(items[0]["text"]) == pending["body"]
        and not items[-1]["user"]
        and items[-1]["text"].strip()
        and sum(t["client"] == pending["message"] for t in texts) == 1,
        WAIT,
    )
    receipt = {
        "command": pending["command"],
        "message": pending["message"],
        "turn": turn["id"],
    }
    return dict(updated, receipts=[*record.get("receipts", ()), receipt])
