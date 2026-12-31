"""Hand one paired text message to the existing desktop writer without resuming it."""

import os
import stat
import subprocess
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from .guard import CLI, CODEX, Hold, require

UNKNOWN = "Cannot verify the regular Codex writer. Leave the chat unchanged."


MOVED = "This chat changed. Check both apps before continuing."


def command(*args):
    return subprocess.check_output(
        args, timeout=6, text=True, stderr=subprocess.DEVNULL
    )


@lru_cache(maxsize=4)
def signed(path, identifier, file_key):
    # Cache only for this process and this exact installed executable.
    requirement = f'anchor apple generic and identifier "{identifier}" and certificate leaf[subject.OU] = "2DC432GLL2"'
    command("/usr/bin/codesign", "--verify", "-R=" + requirement, str(path))


def executable(path, identifier):
    info = path.stat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode), UNKNOWN)
    signed(path, identifier, (info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size))


def process(pid):
    raw = command("/bin/ps", "-www", "-p", str(pid), "-o", "uid=,ppid=,comm=")
    uid, parent, path = raw.strip().split(None, 2)
    require(int(uid) == os.getuid(), UNKNOWN)
    return int(parent), Path(path)


def signed_owner(key):
    """Observe the real desktop's existing writer. Never claim or release its lock."""
    from . import regular

    try:
        require(str(UUID(key)) == key, UNKNOWN)
        lock = CODEX / "thread-writer-locks" / (key + ".lock")
        info = lock.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and lock.resolve(strict=True) == lock
            and info.st_uid == os.getuid()
            and info.st_nlink == 1,
            UNKNOWN,
        )
        # Only open file descriptors can hold the writer lock. Skip mappings
        # and working directories, still checking every process each time.
        fields = command(
            "/usr/sbin/lsof", "-nPX", "-FpuDin", "--", str(lock)
        ).splitlines()
        require(
            len(fields) == 6
            and fields[0].startswith("p")
            and fields[2].startswith("f")
            and fields[1] == f"u{os.getuid()}"
            and fields[3:] == [f"D{info.st_dev:#x}", f"i{info.st_ino}", f"n{lock}"],
            UNKNOWN,
        )
        pid = int(fields[0][1:])
        helper, path = process(pid)
        require(path == CLI, UNKNOWN)
        args = command("/bin/ps", "-www", "-p", str(pid), "-o", "command=")
        require(" app-server --analytics-default-enabled " in args, UNKNOWN)
        main, binary = process(helper)
        frameworks = regular.APP.parents[1] / "Frameworks"
        require(
            main == regular.desktop_pid()
            and binary.is_relative_to(frameworks)
            and binary.name == "Codex (Aperitif)"
            and process(main)[1] == regular.APP,
            UNKNOWN,
        )
        executable(CLI, "codex")
        executable(regular.APP, "com.openai.codex")
        require(os.path.samestat(info, lock.lstat()), UNKNOWN)
        return {
            "pid": pid,
            "desktop": main,
            "inode": info.st_ino,
            "device": info.st_dev,
        }
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Hold(UNKNOWN) from exc


def waiting(client, key):
    queue = client.call("thread/queue/list", {"threadId": key})
    require(not queue.get("nextCursor") and isinstance(queue["data"], list), MOVED)
    return queue["data"]
