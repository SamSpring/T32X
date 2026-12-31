import errno
import os
import socket
import stat
import subprocess
from pathlib import Path

from .guard import Hold, require

APP = Path("/Applications/ChatGPT.app/Contents/MacOS/ChatGPT")

SINGLETON = Path.home() / "Library/Application Support/Codex/SingletonLock"


def verify_inactive_profile():
    """The Mac desktop can leave dangling symlinks behind on clean quit.

    Let the installed app manage those links. Never remove or rename one.
    """
    reason = "Cannot verify that the previous Codex session closed. Left it alone."
    endpoint = SINGLETON.with_name("SingletonSocket")
    try:
        link = SINGLETON.lstat()
    except FileNotFoundError:
        link = None
    if link is not None:
        directory = SINGLETON.parent.lstat()
        require(
            stat.S_ISDIR(directory.st_mode)
            and directory.st_uid == os.getuid()
            and not directory.st_mode & 0o022
            and stat.S_ISLNK(link.st_mode)
            and link.st_uid == os.getuid(),
            reason,
        )
        target = os.readlink(SINGLETON)
        host, _, pid = target.rpartition("-")
        require(
            host == socket.gethostname()
            and pid.isascii()
            and pid.isdecimal()
            and 1 < int(pid) < 2**31
            and str(int(pid)) == pid,
            reason,
        )
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            pass
        except OSError:
            raise Hold(reason) from None
        else:
            raise Hold(reason)
    try:
        info = endpoint.stat()
    except FileNotFoundError:
        pass
    else:
        # macOS can retain a socket inode after its last listener has exited.
        # Only check the private local desktop socket after verifying a dead PID.
        require(
            link is not None
            and endpoint.is_symlink()
            and stat.S_ISSOCK(info.st_mode)
            and endpoint.lstat().st_uid == info.st_uid == os.getuid(),
            reason,
        )
        path = Path(os.readlink(endpoint))
        parent = path.parent.lstat()
        require(
            path.is_absolute()
            and path.name == "SingletonSocket"
            and path.parent.name.startswith("com.openai.codex.")
            and stat.S_ISDIR(parent.st_mode)
            and parent.st_uid == os.getuid()
            and not parent.st_mode & 0o077
            and os.path.samestat(info, path.lstat()),
            reason,
        )
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.4)
            require(
                probe.connect_ex(str(path)) == errno.ECONNREFUSED
                and os.path.samestat(info, endpoint.stat()),
                "The Codex desktop connection is still present. Left it alone.",
            )
    try:
        after = SINGLETON.lstat()
    except FileNotFoundError:
        return
    require(
        link is not None
        and os.path.samestat(link, after)
        and os.readlink(SINGLETON) == target,
        reason,
    )


def desktop_pid():
    rows = subprocess.check_output(
        ["/bin/ps", "-axww", "-o", "pid=,comm="], text=True, timeout=4
    )
    active = []
    for line in rows.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1] == str(APP):
            active.append(int(parts[0]))
    if not active:
        verify_inactive_profile()
        return None
    require(
        len(active) == 1
        and SINGLETON.is_symlink()
        and os.readlink(SINGLETON).endswith("-" + str(active[0])),
        "Codex is starting or closing. Wait for it to finish and try again.",
    )
    return active[0]
