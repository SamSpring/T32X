"""Local conversation checks. No vendor database writes."""

import contextlib
import fcntl
import json
import os
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path.home() / "Library/Application Support/T32X/data"
CODEX = Path.home() / ".codex"
CLI = Path(
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
)
PREFIX = "[T3 Code: this message came through T3 Code's tools, not from the user typing in this chat.]\n\n"


class Hold(Exception):
    """A condition that must stop the handoff without changing either history."""


def require(condition, reason):
    if not condition:
        raise Hold(reason)


def read(path):
    return json.loads(path.read_text())


def persist(path, value, *, create=False):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if create:
            os.link(tmp, path)
        else:
            os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextlib.contextmanager
def gate(folder=PRIVATE):
    """Only T32X's own lock. Never manipulate a Codex or T3 lock."""
    with (folder / "switch.lock").open("a") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Hold("The other side is still working.") from None
        yield


@contextlib.contextmanager
def database(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db
    finally:
        db.close()


def single(rows, reason):
    rows = list(rows)
    require(len(rows) == 1, reason)
    return rows[0]
