"""Send only user-entered text via the regular desktop's native queue."""

import json
import os
import subprocess
import time

from . import catalogue, existing, regular, sharing, transcript
from . import desktop_queue as dq
from . import original_send as send
from .guard import CODEX, Hold, require

BUSY = "Wait for the reply in Codex before sending another message."
OPEN = "Open regular Codex on this Mac, then check the conversation."


def desktop():
    pid = regular.desktop_pid()
    require(pid and dq.process(pid)[1] == regular.APP, OPEN)
    dq.executable(regular.APP, "com.openai.codex")
    return pid


def owner(key):
    existing.identifier(key)
    if os.path.lexists(CODEX / "thread-writer-locks" / (key + ".lock")):
        return dq.signed_owner(key)
    return {"desktop": desktop()}


def wake(key, proof):
    """macOS passes just an ID. The desktop checks for queued input before resuming."""
    require(desktop() == proof["desktop"], OPEN)
    url = "codex://threads/wake/" + existing.identifier(key)
    subprocess.run(
        ["/usr/bin/open", "-g", "-a", str(regular.APP.parents[2]), url],
        check=True,
        capture_output=True,
        timeout=5,
    )


def access(row):
    policy = catalogue.local_state(row)
    return (
        "full-access"
        if policy[0] == "never" and json.loads(policy[1]).get("type") == "disabled"
        else "approval-required"
    )


def idle(c, row, *, new=False):
    key = row["native"]
    require(not transcript.running(transcript.revision(key)), BUSY)
    require(key not in c.call("thread/loaded/list", {})["data"], BUSY)
    if not new:
        goal = c.call("thread/goal/get", {"threadId": key})["goal"]
        require(not goal or goal["status"] == "complete", BUSY)
    existing.no_queue(row, home=CODEX)
    require(not dq.waiting(c, key), BUSY)


def queue(c, row, msg, record, save, proof, state):
    """Write intent before RPC. Never re-submit after an uncertain outcome."""
    key = row["native"]
    text = sharing.plain(msg["text"])
    require("pending" not in record, send.WAIT)
    require(
        owner(key) == proof and catalogue.local_state(row) == state, catalogue.CHANGED
    )
    existing.no_queue(row, home=CODEX)
    require(not dq.waiting(c, key), BUSY)
    require(not transcript.running(transcript.revision(key)), BUSY)
    item = {
        "command": msg["commandId"],
        "message": msg["messageId"],
        "body": sharing.digest(text),
        "prior": sharing.digest(record["history"]),
        "owner": proof,
        "at": time.time(),
    }
    args = {
        "threadId": key,
        "clientUserMessageId": item["message"],
        "input": send.plain_input(text),
    }
    save(dict(record, pending=item))
    try:
        receipt = c.call("thread/queue/add", args)["queuedSubmission"]
        require(
            receipt.get("id")
            and receipt.get("input") == args["input"]
            and receipt.get("clientUserMessageId") == item["message"]
            and not receipt.get("responsesapiClientMetadata"),
            send.WAIT,
        )
        pending = dict(item, queued=receipt["id"])
        save(dict(record, pending=pending))
    except Exception as exc:
        raise Hold(send.WAIT) from exc
    return pending


def notify(key, pending):
    # One wake per accepted send, never on a replay. Queue pickup can win
    # this race. The desktop treats an empty queue as a no-op.
    try:
        wake(key, pending["owner"])
    except (Hold, OSError, subprocess.SubprocessError):
        print(
            "Codex accepted the message. Open the chat in Codex to check pickup. Do not resend.",
            flush=True,
        )
