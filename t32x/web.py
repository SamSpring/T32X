import os
import subprocess
from pathlib import Path

from .guard import read, require

ORIGIN = "http://127.0.0.1:39148"


def host_env(cfg):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CODEX_", "T3CODE_", "ELECTRON_"))
    }
    env["T3CODE_HOME"] = cfg["t3Home"]
    return env


def command(cfg, *args):
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CODEX_", "T3CODE_"))
    }
    env["T3CODE_HOME"] = cfg["t3Home"]
    return subprocess.check_output(
        [str(Path.home() / ".t3/bin/t3"), "auth", *args],
        env=env,
        timeout=10,
        stderr=subprocess.DEVNULL,
    )


def runtime(cfg):
    info = read(Path(cfg["t3Home"]) / "userdata/server-runtime.json")
    require(
        info["host"] == "127.0.0.1"
        and info["port"] == 39148
        and info["origin"].rstrip("/") == ORIGIN,
        "Wrong T3 listener.",
    )
    process = subprocess.check_output(
        ["ps", "-p", str(int(info["pid"])), "-o", "command="], text=True
    )
    require(
        process.strip().endswith(
            f" serve --mode desktop --no-browser --base-dir {cfg['t3Home']} --host 127.0.0.1 --port 39148"
        ),
        "Wrong T3 service.",
    )
    listener = subprocess.check_output(
        ["lsof", "-nP", "-a", "-p", str(info["pid"]), "-iTCP:39148", "-sTCP:LISTEN"],
        text=True,
    )
    require("127.0.0.1:39148 (LISTEN)" in listener, "T3 listener changed.")
    return info["ownerId"]
