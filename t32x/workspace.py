import json
import socket

from .guard import CODEX, Hold, database, require


def no_queue(pair, *, home=CODEX):
    reason = "The desktop has a queued message. Review it before reopening."
    entries = []
    with database(home / ".codex-global-state.sqlite") as db:
        for row in db.execute(
            "SELECT value FROM settings WHERE key='queued-follow-ups'"
        ):
            queued = json.loads(row[0])
            for key in (pair["native"], "local:" + pair["native"]):
                items = queued.get(key, [])
                require(isinstance(items, list), reason)
                entries.extend(items)
    require(not entries, reason)


def check_address(port=39148):
    # Match the T3 listener when macOS is retaining recently closed TCP pairs.
    # An active listener must still block launch. Never share a listening port.
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
            probe.listen(1)
        except OSError:
            raise Hold(
                "The private T3 address is in use. No other app was stopped."
            ) from None
