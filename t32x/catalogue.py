"""Read the local desktop's project map and the current account's interactive chats."""

import json
import re
import sqlite3
import subprocess
from collections import Counter
from functools import lru_cache
from pathlib import Path

from . import existing, sharing
from .guard import CODEX, database, read, require

LOOSE = "t32x-unfiled"
CHANGED = "The chat or project changed. Check its current location in Codex."
DEFAULT_ROOT = Path.home() / "Documents" / "Codex"


def paired_repository(scope, t3=existing.T3):
    """Let T3 group the selected original and its old local project for display.

    A folder match alone cannot identify a project. Check the recorded pair
    and a single clean GitHub origin. Never forward arbitrary remote URLs.
    """
    old = scope.get("preserved")
    if not old or not old["archived"]:
        return None
    original = scope["original"]
    root = original["root"]
    try:
        with database(t3) as db:
            rows = db.execute(
                "select workspace_root from projection_projects where project_id=? "
                "and archived_at is null and deleted_at is null",
                (old["project"],),
            ).fetchall()
        if len(rows) != 1 or not existing.same_root(root, rows[0][0]):
            return None
    except sqlite3.Error:
        return None
    identity = repository_identity(root)
    if identity and identity["name"].casefold() == original["name"].casefold():
        return identity
    return None


def repository_identity(root):
    """Only inspect this checkout's local config. A change invalidates the cache."""
    try:
        path = Path(root) / ".git" / "config"
        if not path.is_file() or path.resolve() != path:
            return None
        info = path.stat()
        return _origin(path, (info.st_dev, info.st_ino, info.st_ctime_ns))
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


@lru_cache(maxsize=32)
def _origin(path, version):
    url = subprocess.run(
        [
            "/usr/bin/git",
            "config",
            "--file",
            str(path),
            "--no-includes",
            "--get-all",
            "remote.origin.url",
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=2,
    ).stdout.strip()
    match = re.fullmatch(r"https://github\.com/([\w-]+)/([\w.-]+?)\.git", url, re.ASCII)
    if not match:
        return None
    owner, name = match.groups()
    return {
        "canonicalKey": f"github.com/{owner}/{name}".lower(),
        "locator": {"source": "git-remote", "remoteName": "origin", "remoteUrl": url},
        "rootPath": str(path.parent.parent),
        "displayName": f"{owner}/{name}",
        "provider": "github",
        "owner": owner,
        "name": name,
    }


def sidebar_groups(config, groups):
    """Match explicitly paired checkouts for T3 display only. Never change routing."""
    data = existing.T3.parent
    local, shared = config["localEnvironment"], config["environment"]
    if local == shared or (data / "environment-id").read_text().strip() != local:
        return {}
    settings = read(data / "client-settings.json")
    overrides = settings.get("sidebarProjectGroupingOverrides", {})

    def mode(env, root):
        return overrides.get(
            f"{env}:{root}", settings.get("sidebarProjectGroupingMode", "repository")
        )

    result = {}
    links = config["links"]
    for field in ("localId", "project", "desktop"):
        if len({entry[field] for entry in links}) != len(links):
            return {}
    with database(existing.T3) as db:
        for entry in links:
            pid = entry["project"]
            group = groups.get(pid)
            if not group or any(
                group[k] != entry[k] for k in ("desktop", "name", "root")
            ):
                continue
            rows = db.execute(
                "select workspace_root from projection_projects where project_id=? and title=? "
                "and archived_at is null and deleted_at is null",
                (entry["localId"], entry["localTitle"]),
            ).fetchall()
            root = group["root"]
            if len(rows) != 1 or not existing.same_root(root, rows[0][0]):
                continue
            # A nested project shares the remote of its parent. T3 must use
            # the same relative path on BOTH sides or these groups can collide.
            base = Path(entry["repositoryRoot"])
            checkout = Path(root)
            if base != checkout:
                if (
                    base not in checkout.parents
                    or mode(local, rows[0][0]) != "repository_path"
                    or mode(shared, root) != "repository_path"
                ):
                    continue
                while checkout != base and not (checkout / ".git").exists():
                    checkout = checkout.parent
                if checkout != base:
                    continue
            identity = repository_identity(base)
            if not identity or identity["canonicalKey"] != entry["repository"]:
                continue
            if entry["display"] not in (group["name"], entry["localTitle"]):
                continue
            result[pid] = (entry["display"], identity)
    return result


def desktop(home=CODEX):
    with database(home / ".codex-global-state.sqlite") as db:

        def read_setting(name):
            r = db.execute(
                "select value from settings where scope='global' and key=?", (name,)
            ).fetchone()
            return json.loads(r[0]) if r else {}

        return (
            read_setting("local-projects"),
            read_setting("app-server-project-id-by-legacy-project-id-by-host").get(
                "local:" + str(home), {}
            ),
            read_setting("thread-project-assignments"),
            read_setting("thread-project-membership-host-ids"),
        )


def projects(saved, mapping, native):
    """The same folder may belong to several projects. Never infer membership from it."""
    result = {}
    counts = Counter(mapping.get(k) for k in saved if not k.startswith("g-p-"))
    for key, row in saved.items():
        pid = mapping.get(key)
        ref = native.get(pid)
        if (
            key.startswith("g-p-")
            or row.get("id") != key
            or not ref
            or counts[pid] != 1
            or ref["name"] != row["name"]
            or not row["name"].strip()
        ):
            continue
        roots = [r["path"] for r in ref["roots"]]
        old = row["rootPaths"]
        # A saved project may still list a retired extra work folder. Only
        # the intersection can be offered as a working directory.
        verified = [v for v in roots if v in old and Path(v).is_absolute()]
        if (roots or old) and (
            not verified or verified[0] != roots[0] or old[0] != roots[0]
        ):
            continue
        result[pid] = {
            "project": pid,
            "desktop": key,
            "name": row["name"],
            "roots": verified,
            "root": verified[0] if verified else str(DEFAULT_ROOT),
        }
    return result


def imported(t3=existing.T3):
    """Suppress a second row for a currently visible import or its provider continuation."""
    keys = set()
    with database(t3) as db:
        for r in db.execute(
            "select t.thread_id,json_extract(p.payload_json,'$.nativeThreadRef.nativeId') "
            "from orchestration_v2_projection_threads t left join "
            "orchestration_v2_projection_provider_threads p on p.thread_id=t.thread_id "
            "where json_extract(t.payload_json,'$.deletedAt') is null "
            "and json_extract(t.payload_json,'$.archivedAt') is null"
        ):
            keys.add(r[0].removeprefix("import:codex:"))
            if r[1]:
                keys.add(r[1])
    return keys


def membership(t, groups, assignments, hosts):
    key = t["id"]
    saved = assignments.get(key)
    pid = t["projectId"]
    if hosts.get(key) not in ("local", None):
        return None
    if saved is not None:
        if saved.get("projectKind") != "local":
            return None
        candidates = [
            p for p in groups.values() if p["desktop"] == saved.get("projectId")
        ]
        if len(candidates) != 1 or pid not in (None, candidates[0]["project"]):
            return None
        return candidates[0]
    return groups.get(pid or LOOSE)


def location(t, group, trial):
    title = t["name"] or " ".join(t["preview"].split())[:80]
    root = group["root"]
    return dict(
        group,
        native=t["id"],
        title=title,
        model=t["model"],
        effort=t["reasoningEffort"],
        source=t["source"],
        assigned=t["projectId"],
        cwd=t["cwd"],
        root=root,
        created=t["createdAt"],
        updated=t["updatedAt"],
        recency=t.get("recencyAt") or t["updatedAt"],
        shell=trial["t3Project"]
        if group["project"] == trial["nativeProject"]
        else group["project"],
    )


def allowed(t):
    return (
        t["source"] in ("vscode", "cli", "appServer")
        and not t["ephemeral"]
        and not t.get("attachedToThreadId")
        and t["modelProvider"] == "openai"
        and t.get("canAcceptDirectInput") is not False
        and t["model"]
        and t["reasoningEffort"]
        and (t.get("preview") or "").strip()
        and t.get("cwd")
    )


def project_list(c):
    return {p["id"]: p for p in existing.pages(c, "project/list", {"limit": 100})}


def scan(c, cfg, pair, *, include_imports=False):
    saved, mapping, assignments, hosts = desktop()
    groups = projects(saved, mapping, project_list(c))
    groups[LOOSE] = {
        "project": LOOSE,
        "desktop": None,
        "name": "Codex · No project",
        "roots": [],
        "root": str(DEFAULT_ROOT),
    }
    blocked = set() if include_imports else imported()
    blocked.add(pair["native"])
    entries = {}
    for t in existing.pages(
        c,
        "thread/list",
        {"limit": 100, "currentAccountOnly": True, "useStateDbOnly": True},
    ):
        if t["id"] in blocked or not allowed(t):
            continue
        group = membership(t, groups, assignments, hosts)
        if group:
            entries[existing.identifier(t["id"])] = location(t, group, cfg)
    return groups, entries


def scope(row):
    return {
        k: row[k]
        for k in (
            "native",
            "project",
            "desktop",
            "assigned",
            "cwd",
            "source",
            "model",
            "effort",
        )
    }


def local_state(row, home=CODEX):
    """Check policy and native ownership from the current local record without changing either."""
    with database(home / "state_5.sqlite") as db:
        r = db.execute(
            "select project_id,cwd,model,reasoning_effort,source,approval_mode,sandbox_policy,updated_at_ms "
            "from threads where id=? and archived=0 and attached_thread_parent_id is null "
            "and model_provider='openai'",
            (row["native"],),
        ).fetchone()
    require(
        r
        and tuple(r[:5])
        == (row["assigned"], row["cwd"], row["model"], row["effort"], row["source"]),
        CHANGED,
    )
    return tuple(r[5:])


def verify(c, row, cfg, *, new=False):
    """Confirm both project records and this exact active, visible native identity."""
    key = row["native"]
    saved, ids, assignments, hosts = desktop()
    pid = row["project"]
    if pid == LOOSE:
        require(not row["assigned"] and key not in assignments, CHANGED)
        groups = {LOOSE: row}
    else:
        project = c.call("project/read", {"projectId": pid})["project"]
        groups = projects(saved, ids, {pid: project})
        require(pid in groups and row["roots"] == groups[pid]["roots"], CHANGED)
    t = c.call("thread/read", {"threadId": key, "includeTurns": False})["thread"]
    group = membership(t, groups, assignments, hosts)
    require(
        t["id"] == key
        and group
        and scope(location(t, group, cfg)) == scope(row)
        and t["modelProvider"] == "openai"
        and not t.get("ephemeral")
        and not t.get("attachedToThreadId")
        and t.get("canAcceptDirectInput") is not False,
        CHANGED,
    )
    if not new:
        require(allowed(t), CHANGED)
        listed = c.call(
            "thread/list",
            {
                "includedThreadIds": [key],
                "currentAccountOnly": True,
                "useStateDbOnly": True,
                "limit": 1,
            },
        )["data"]
        require(len(listed) == 1 and listed[0]["id"] == key, CHANGED)
    return t


def discovery(c, row, expected):
    """Record first-turn visibility independently of direct reads and pinning."""
    key = row["native"]
    project = row["assigned"]
    saved, mapping, assignments, hosts = desktop()
    assignment = assignments.get(key)
    if project is None:
        linked = not assignment and row["project"] == LOOSE
    else:
        linked = bool(
            assignment
            and assignment.get("projectKind") == "local"
            and assignment.get("projectId") == row["desktop"]
            and row["desktop"] in saved
            and mapping.get(row["desktop"]) == project
        )
    result = {
        "desktop": linked and hosts.get(key) in (None, "local"),
        "native": row["project"] == expected["project"] == (project or LOOSE),
        "source": row["source"] == expected["source"],
        "name": sharing.digest(row["title"]) == expected["title"],
        "phone": "unconfirmed",
    }
    for indexed, label in [(True, "database"), (False, "ordinary")]:
        args = {"limit": 100, "currentAccountOnly": True, "useStateDbOnly": indexed}
        if project:
            args["projectId"] = project
        result[label] = any(
            t["id"] == key
            and t["projectId"] == project
            and t["source"] == expected["source"]
            and t["modelProvider"] == "openai"
            and bool((t.get("preview") or "").strip())
            and t["name"] == row["title"]
            for t in existing.pages(c, "thread/list", args)
        )
    return result
