"""Start the paired local connection. A launch never sends a message."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from t32x import (
    desktop_queue,
    library,
    menu_status,
    native_link,
    native_runtime,
    regular,
    selected,
    sharing,
    web,
    workspace,
)
from t32x.guard import CLI, CODEX, PRIVATE, Hold, gate, persist, read, require
from t32x.session import Client

T3 = Path.home() / ".t3/bin/t3"
HOST = PRIVATE / "host"
DENIED = "Review this Mac’s T3 pairing before continuing."


class Bridge:
    def __init__(self, cfg, host, reader):
        self.cfg = cfg
        self.host, self.reader = host, reader
        self.pair = {"native": None, "t3": None}
        self.deliveries = set()
        self.library = None
        self.lock = asyncio.Lock()
        self.pairing = False

    def verify(self):
        require(
            self.reader.poll() is None and self.host.poll() is None,
            "Local service stopped.",
        )
        base = HOST / "userdata"
        info = read(base / "server-runtime.json")
        require(
            info["pid"] == self.host.pid
            and info["host"] == "127.0.0.1"
            and info["port"] == 39148
            and (base / "environment-id").read_text().strip()
            == self.cfg["environment"],
            DENIED,
        )

    def bound(self):
        self.verify()
        require(native_runtime.linked(self.cfg), DENIED)
        if self.library is None:
            if self.pairing and not library.GRANT.exists():
                persist(
                    library.GRANT,
                    {
                        "environment": self.cfg["environment"],
                        "pairing": sharing.digest(read(selected.ACCESS)),
                        "marker": "",
                        "mode": "desktop-user-existing-access",
                    },
                    create=True,
                )
            self.library = library.Library(self)
        self.library.verify()

    async def join(self):
        async with self.lock:
            await asyncio.to_thread(self.bound)


async def serve(bridge, connect):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, stop.set)
    if library.GRANT.exists():
        await bridge.join()
    else:
        require(connect, "Choose Connect T3 first.")
        bridge.pairing = True
    token = None
    async with native_link.serve(bridge):
        try:
            if bridge.pairing:
                menu_status.report(bridge, pairing=True)
                if not await asyncio.to_thread(native_runtime.linked, bridge.cfg):
                    token = await asyncio.to_thread(native_runtime.invite, bridge.cfg)
                end = loop.time() + 120
                while bridge.library is None:
                    if stop.is_set():
                        return
                    require(loop.time() < end, "The invitation expired.")
                    menu_status.report(bridge, pairing=True)
                    if await asyncio.to_thread(native_runtime.linked, bridge.cfg):
                        await bridge.join()
                        break
                    await asyncio.sleep(1)
                bridge.pairing = False
            while True:
                menu_status.report(bridge)
                if stop.is_set():
                    if not bridge.deliveries:
                        try:
                            with gate():
                                return
                        except Hold:
                            pass
                    stop.clear()
                await asyncio.to_thread(bridge.library.verify)
                await asyncio.sleep(1)
        finally:
            if token and any(
                item["id"] == token
                for item in json.loads(
                    web.command(bridge.cfg, "pairing", "list", "--json")
                )
            ):
                web.command(bridge.cfg, "pairing", "revoke", token)


def child(stack, args, env, cwd):
    proc = subprocess.Popen(
        args,
        env=env,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    def finish():
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)

    stack.callback(finish)
    return proc


def wait(proc, path):
    for _ in range(200):
        require(proc.poll() is None, "Local service could not start.")
        if path.exists():
            return
        time.sleep(0.1)
    raise Hold("Check the installed app versions and try again.")


def main():
    os.umask(0o077)
    require(
        len(sys.argv) == 2 and sys.argv[1] in ("open-codex", "pair-desktop"),
        "Use the menu.",
    )
    for folder in (PRIVATE, HOST, library.FOLDER):
        folder.mkdir(mode=0o700, exist_ok=True, parents=True)
        library.protected(folder)
    desktop_queue.executable(regular.APP, "com.openai.codex")
    desktop_queue.executable(CLI, "codex")
    info = selected.MAC.stat()
    selected.signed(
        selected.MAC, "com.t3tools.t3code", (info.st_dev, info.st_ino, info.st_ctime_ns)
    )
    if regular.desktop_pid() is None:
        subprocess.run(
            ["/usr/bin/open", "-g", regular.APP.parents[2]], check=True, timeout=15
        )
    with ExitStack() as stack:
        stack.enter_context(gate(HOST))
        workspace.check_address()
        workspace.check_address(native_link.PORT)
        directory = Path(
            stack.enter_context(TemporaryDirectory(prefix="t32x-", dir="/private/tmp"))
        )
        socket = directory / "reader.sock"
        version = (
            subprocess.check_output([CLI, "--version"], text=True, timeout=10)
            .strip()
            .split()[-1]
        )
        cfg = dict(
            t3Home=str(HOST),
            socket=str(socket),
            version=version,
            instance="codex",
            nativeProject=None,
            t3Project=None,
        )
        env = web.host_env(cfg)
        env["CODEX_HOME"] = str(CODEX)
        runtime = HOST / "userdata/server-runtime.json"
        require(not os.path.lexists(runtime), "Check the previous T3 connection first.")
        subprocess.run(
            [T3, "environment", "name", "--base-dir", HOST, "T32X"],
            env=env,
            cwd=HOST,
            check=True,
            capture_output=True,
            timeout=12,
        )
        server = child(
            stack,
            [
                T3,
                "serve",
                "--mode",
                "desktop",
                "--no-browser",
                "--base-dir",
                HOST,
                "--host",
                "127.0.0.1",
                "--port",
                "39148",
            ],
            env,
            HOST,
        )
        wait(server, runtime)
        cfg["environment"] = (HOST / "userdata/environment-id").read_text().strip()
        require(read(runtime)["pid"] == server.pid and web.runtime(cfg), DENIED)
        proc = child(
            stack,
            [
                CLI,
                "app-server",
                "--listen",
                "unix://" + str(socket),
                "-c",
                "thread_unload_delay_secs=1",
            ],
            env,
            directory,
        )
        wait(proc, socket)
        with Client(cfg) as client:
            require(
                not client.call("thread/loaded/list", {})["data"],
                "Check the local reader.",
            )
        asyncio.run(serve(Bridge(cfg, server, proc), sys.argv[1] == "pair-desktop"))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            str(error)
            if isinstance(error, Hold)
            else "Check the desktop apps and pairing (" + type(error).__name__ + ").",
            file=sys.stderr,
        )
        sys.exit(1)
