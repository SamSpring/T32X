"""A scoped connection to the Codex app server. No account or daemon configuration."""

import json
import os
import stat
import time
from pathlib import Path

from websockets.sync.client import unix_connect

from .guard import Hold, require


def connect(cfg):
    path = Path(cfg["socket"])
    for p in {path.parent, path.resolve(strict=True).parent}:
        s = p.stat()
        require(
            s.st_uid == os.getuid() and not s.st_mode & 0o077,
            "Service directory is not private.",
        )
    s = path.stat()
    require(
        s.st_uid == os.getuid() and stat.S_ISSOCK(s.st_mode),
        "Not a local Codex service.",
    )
    return unix_connect(
        str(path),
        open_timeout=5,
        close_timeout=1,
        max_size=32 * 1024 * 1024,
        proxy=None,
    )


class Client:
    def __init__(self, cfg):
        self.ws = connect(cfg)
        self.count = 0
        try:
            info = self.call(
                "initialize",
                {
                    "clientInfo": {"name": "t32x", "version": "0.1"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            require(
                "/" + cfg["version"] + " " in info["userAgent"],
                "Codex service version changed.",
            )
            self.send({"method": "initialized"})
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.ws.close()

    def send(self, data):
        self.ws.send(json.dumps(data))

    def receive(self, timeout):
        data = json.loads(self.ws.recv(timeout=timeout))
        if "id" in data and "method" in data:
            self.send(
                {
                    "id": data["id"],
                    "error": {
                        "code": -32601,
                        "message": "Unavailable in read-only client",
                    },
                }
            )
        return data

    def call(self, method, params):
        self.count += 1
        self.send({"id": self.count, "method": method, "params": params})
        end = time.monotonic() + 12
        while time.monotonic() < end:
            data = self.receive(max(0.1, end - time.monotonic()))
            if "method" not in data and data.get("id") == self.count:
                if "error" in data:
                    raise Hold(f"Codex declined {method}. Check the original chat.")
                return data["result"]
        raise Hold("Codex did not finish the check.")
