"""Create only in response to the first real message in a paired T3 project."""

import os
import time

from . import catalogue, existing, original_view, sharing, transcript
from . import desktop_delivery as delivery
from .guard import CODEX, Hold, gate, persist, read, require
from .session import Client

UNSUPPORTED = "Start a plain text Codex chat in the project folder. Use Codex for files or worktrees."
UNCERTAIN = "Check the new chat in Codex first. Do not repeat the message."


def parse(p, instance):
    from .native_link import PhoneInput

    require(
        set(p)
        <= {
            "threadId",
            "commandId",
            "projectId",
            "title",
            "generateTitle",
            "workspaceStrategy",
            "modelSelection",
            "initialMessage",
            "interactionMode",
            "runtimeMode",
            "creationSource",
        }
        and p.get("creationSource") == ("mobile" if type(p) is PhoneInput else "web")
        and p.get("interactionMode") == "default"
        and p.get("runtimeMode")
        in ("full-access", "approval-required", "auto", "auto-accept-edits"),
        UNSUPPORTED,
    )
    root = p["workspaceStrategy"]
    require(root.get("type") == "root" and set(root) <= {"type", "branch"}, UNSUPPORTED)
    msg = p["initialMessage"]
    require(
        set(msg) == {"messageId", "text", "attachments"} and msg["attachments"] == [],
        UNSUPPORTED,
    )
    text = sharing.plain(msg["text"])
    for ident in [p["threadId"], p["commandId"], msg["messageId"]]:
        existing.identifier(ident)
    require(len({p["threadId"], p["commandId"], msg["messageId"]}) == 3, UNSUPPORTED)
    model = p["modelSelection"]
    options = model.get("options", [])
    require(
        set(model) <= {"instanceId", "model", "options"}
        and model["instanceId"] == instance
        and isinstance(model["model"], str)
        and (
            options == []
            or len(options) == 1
            and options[0]["id"] == "reasoningEffort"
            and set(options[0]) == {"id", "value"}
        ),
        UNSUPPORTED,
    )
    return {"commandId": p["commandId"], "messageId": msg["messageId"], "text": text}


def model_choice(c, model):
    options = list(existing.pages(c, "model/list", {}))
    option = next((m for m in options if m["model"] == model["model"]), None)
    reason = "Choose a supported Codex model and effort in T3."
    require(option, reason)
    effort = (model.get("options") or [{"value": option["defaultReasoningEffort"]}])[0][
        "value"
    ]
    require(
        effort in [i["reasoningEffort"] for i in option["supportedReasoningEfforts"]],
        reason,
    )
    return option["model"], effort


def title(p, marker):
    value = " ".join((p.get("title") or p["initialMessage"]["text"]).split())
    if (
        p.get("generateTitle")
        or not value
        or value.lower() in ("new thread", "new chat")
    ):
        value = " ".join(p["initialMessage"]["text"].split())[:72]
    if value.startswith(marker):
        return value[:128]
    value = value.removeprefix("* ")
    return marker + value[:125]


def allocate(c, group, name, choice, mode, remember):
    """Persist the native name and project, release the empty reader, then queue.
    No turn is started by this service. Only the ordinary desktop processes the input.
    """
    model, effort = choice
    args = {
        "cwd": group["root"],
        "modelProvider": "openai",
        "model": model,
        "allowProviderModelFallback": False,
        "historyMode": "paginated",
        "ephemeral": False,
    }
    if group["project"] != catalogue.LOOSE:
        args["projectId"] = group["project"]
    if mode != "full-access":
        args["approvalPolicy"] = "on-request"
    result = c.call("thread/start", args)
    thread = result["thread"]
    key = existing.identifier(thread["id"])
    ref = {"threadId": key}
    try:
        remember(key)
        require(
            thread["projectId"] == args.get("projectId")
            and thread["source"] in ("vscode", "appServer", "cli")
            and thread["modelProvider"] == "openai"
            and thread["cwd"] == group["root"]
            and not thread.get("turns")
            and not thread["ephemeral"],
            UNCERTAIN,
        )
        c.call("thread/name/set", dict(ref, name=name))
        c.call("thread/settings/update", dict(ref, model=model, effort=effort))
    finally:
        c.call("thread/unsubscribe", ref)
    for _ in range(48):
        if key not in c.call("thread/loaded/list", {})["data"] and not os.path.lexists(
            CODEX / "thread-writer-locks" / (key + ".lock")
        ):
            break
        time.sleep(0.1)
    else:
        raise Hold(UNCERTAIN)
    saved = c.call("thread/read", dict(ref, includeTurns=False))["thread"]
    require(
        saved["id"] == key
        and saved["name"] == name
        and saved["source"] == thread["source"]
        and saved["projectId"] == args.get("projectId")
        and saved["status"]["type"] == "notLoaded"
        and saved["model"] == model
        and saved["reasoningEffort"] == effort
        and not saved["preview"]
        and saved["modelProvider"] == "openai"
        and saved["cwd"] == group["root"],
        UNCERTAIN,
    )
    return saved


def launch(library, p, peer, port):
    msg = parse(p, library.cfg["instance"])
    alias = p["threadId"]
    fingerprint = sharing.digest(p)
    path = library.folder / ("draft-" + alias + ".json")
    with library.creation, gate(), Client(library.cfg) as c:
        library.authorize(peer, port)
        if os.path.lexists(path):
            record = read(path)
            require(
                record["request"] == fingerprint
                and record.get("native")
                and record["pairing"] == library.binding,
                UNCERTAIN,
            )
            chat = library.chat(record["native"])
            require(
                chat.record
                and ((chat.pending() or {}).get("queued") or chat.record["receipts"]),
                UNCERTAIN,
            )
            return chat.current()
        groups, entries = catalogue.scan(c, library.cfg, library.pair)
        pid = (
            library.cfg["nativeProject"]
            if p["projectId"] == library.cfg["t3Project"]
            else p["projectId"]
        )
        group = groups.get(pid)
        require(
            group
            and group == library.groups.get(pid)
            and alias not in entries
            and alias not in library.aliases
            and os.path.isdir(group["root"]),
            UNSUPPORTED,
        )
        choice = model_choice(c, p["modelSelection"])
        label = title(p, library.grant["marker"])
        desktop = delivery.desktop()
        record = {
            "request": fingerprint,
            "pairing": library.binding,
            "command": msg["commandId"],
            "message": msg["messageId"],
            "project": pid,
        }
        # Reserve the client's identities before any native creation request.
        for item in library.folder.glob("draft-*.json"):
            old = read(item)
            require(
                old["command"] != record["command"]
                and old["message"] != record["message"],
                UNCERTAIN,
            )
        persist(path, record, create=True)

        def remember(key):
            record.update(native=key)
            persist(path, record)

        try:
            t = allocate(c, group, label, choice, p["runtimeMode"], remember)
            key = t["id"]
            row = catalogue.location(t, group, library.cfg)
            library.authorize(peer, port)
            catalogue.verify(c, row, library.cfg, new=True)
            state = catalogue.local_state(row)
            require(
                not c.call("thread/turns/list", {"threadId": key, "limit": 1})["data"],
                UNCERTAIN,
            )
            delivery.idle(c, row, new=True)
            require(delivery.owner(key) == {"desktop": desktop}, UNCERTAIN)
            chat = library.prepare_new(row, alias)
            with chat.lock:
                view = original_view.Display(
                    dict(row, runtime=delivery.access(row)),
                    [],
                    [],
                    library.cfg["instance"],
                )
                created = {
                    "project": pid,
                    "source": t["source"],
                    "title": sharing.digest(label),
                }
                pending = delivery.queue(
                    c,
                    row,
                    msg,
                    dict(chat.initial(), created=created),
                    chat.save,
                    {"desktop": desktop},
                    state,
                )
                chat.view = view.accepted(pending, msg["text"], pending["at"])
                chat.last_read = time.monotonic()
                chat.version = transcript.revision(key)
                library.expose(row, alias)
        except Exception as exc:
            raise Hold(UNCERTAIN) from exc
    delivery.notify(key, pending)
    return chat.view
