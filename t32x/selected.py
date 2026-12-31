import subprocess
from functools import lru_cache
from pathlib import Path

from . import desktop_queue
from .guard import PRIVATE, Hold

ACCESS = PRIVATE / "native-access.json"


APP = Path("/Applications/T3 Code (Beta).app/Contents")


MAC = APP / "MacOS/T3 Code (Beta)"


HELPER = (
    APP / "Frameworks/T3 Code (Beta) Helper.app/Contents/MacOS/T3 Code (Beta) Helper"
)


@lru_cache(maxsize=4)
def signed(binary, identifier, file_key):
    requirement = f'anchor apple generic and identifier "{identifier}" and certificate leaf[subject.OU] = "ARK85ZXQ4Z"'
    desktop_queue.command(
        "/usr/bin/codesign", "--verify", "-R=" + requirement, str(binary)
    )


def desktop_peer(peer, port):
    """Keep the additional project off browsers and other loopback clients."""
    try:
        if not peer or peer[0] != "127.0.0.1":
            return False
        endpoint = f"n127.0.0.1:{peer[1]}->127.0.0.1:{port}"
        lines = desktop_queue.command(
            "/usr/sbin/lsof",
            "-nPX",
            "-a",
            "-c",
            "T3 Code",
            f"-iTCP:{port}",
            "-sTCP:ESTABLISHED",
            "-Fpnu",
        ).splitlines()
        matches = []
        pid = None
        for line in lines:
            if line.startswith("p"):
                pid = int(line[1:])
            elif line == endpoint:
                matches.append(pid)
        if len(matches) != 1 or not matches[0]:
            return False
        parent, helper = desktop_queue.process(matches[0])
        if helper != HELPER or desktop_queue.process(parent)[1] != MAC:
            return False
        for binary, name in (
            (HELPER, "com.t3tools.t3code.helper"),
            (MAC, "com.t3tools.t3code"),
        ):
            info = binary.stat()
            if binary.resolve(strict=True) != binary:
                return False
            signed(binary, name, (info.st_dev, info.st_ino, info.st_ctime_ns))
        return True
    except (ValueError, OSError, subprocess.SubprocessError, Hold):
        return False


authorized_peer = desktop_peer
