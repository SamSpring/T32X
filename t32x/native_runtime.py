import json
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

from . import native_link as link
from . import sharing, web
from .guard import PRIVATE, ROOT, Hold, database, persist, read, require

ACCESS = PRIVATE / "native-access.json"


def active_sessions(home):
    """Read T3's current authorization rows. Never cache an authorization decision."""
    path = Path(home) / "userdata/statev2.sqlite"
    try:
        with database(path) as db:
            rows = db.execute(
                "SELECT session_id,client_label,client_ip_address,scopes,client_device_type,"
                "method,datetime(expires_at) FROM auth_sessions WHERE revoked_at IS NULL AND "
                "(datetime(expires_at) IS NULL OR datetime(expires_at)>datetime('now'))"
            ).fetchall()
            require(
                all(
                    r[4] == "desktop" and r[5] == "dpop-access-token" and r[6]
                    for r in rows
                ),
                "Unverified T3 authorization.",
            )
            return [
                {
                    "sessionId": r[0],
                    "client": {"label": r[1], "ipAddress": r[2]},
                    "scopes": json.loads(r[3]),
                }
                for r in rows
            ]
    except (sqlite3.Error, TypeError, ValueError, OSError) as exc:
        raise Hold("Cannot read the T3 pairing. Check the desktop connection.") from exc


def linked(cfg):
    if not ACCESS.exists():
        return False
    entry = read(ACCESS)
    require(
        entry["environment"] == cfg["environment"],
        "The saved T3 connection changed.",
    )
    sessions = (
        active_sessions(cfg["t3Home"])
        if "identity" in entry and "t3Home" in cfg
        else json.loads(web.command(cfg, "session", "list", "--json"))
    )
    require(len(sessions) <= 1, "Another device is linked to the private T3 host.")
    if not sessions:
        return False
    auth = sessions[0]
    require(
        auth.get("client", {}).get("label") == entry["label"]
        and auth["client"].get("ipAddress") == "127.0.0.1"
        and sorted(auth.get("scopes", ()))
        == ["orchestration:operate", "orchestration:read"],
        "The T3 client does not match this Mac's invitation.",
    )
    identity = sharing.digest(auth["sessionId"])
    if "identity" not in entry:
        persist(ACCESS, dict(entry, identity=identity))
    else:
        require(entry["identity"] == identity, "Different T3 authorization.")
    return True


def invite(cfg):
    require(
        not json.loads(web.command(cfg, "session", "list", "--json")), "Already linked."
    )
    require(
        not json.loads(web.command(cfg, "pairing", "list", "--json")),
        "Pending invitation.",
    )
    label = "T32X Mac " + uuid4().hex[:12]
    app = Path("/Applications/T3 Code (Beta).app")
    require(app.is_dir() and not app.is_symlink(), "T3 Code is not installed here.")
    subprocess.run(
        ["/usr/bin/codesign", "--verify", str(app)],
        check=True,
        timeout=15,
        capture_output=True,
    )
    subprocess.run(
        [
            str(Path.home() / ".t3/bin/t3"),
            "environment",
            "name",
            "--base-dir",
            cfg["t3Home"],
            "T32X",
        ],
        env=web.host_env(cfg),
        check=True,
        capture_output=True,
        timeout=10,
    )
    token = json.loads(
        web.command(
            cfg,
            "pairing",
            "create",
            "--ttl",
            "2m",
            "--scope",
            "orchestration:read",
            "--scope",
            "orchestration:operate",
            "--label",
            label,
            "--base-url",
            link.ORIGIN,
            "--json",
        )
    )
    try:
        require(
            token["pairUrl"].startswith(link.ORIGIN + "/pair#"),
            "Unexpected pairing destination.",
        )
        persist(
            ACCESS,
            {"environment": cfg["environment"], "label": label},
        )
        subprocess.run(
            ["/usr/bin/swift", str(ROOT / "t32x/pair_t3.swift")],
            input=(token["pairUrl"] + "\n").encode(),
            capture_output=True,
            check=True,
            timeout=32,
        )
    except BaseException:
        if any(
            t["id"] == token["id"]
            for t in json.loads(web.command(cfg, "pairing", "list", "--json"))
        ):
            web.command(cfg, "pairing", "revoke", token["id"])
        raise
    return token["id"]
