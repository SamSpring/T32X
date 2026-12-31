"""Status for the owning menu process. Never write a title, path or message."""

import os
import time

from .guard import PRIVATE, persist


def report(trial, *, pairing=False):
    now = time.monotonic()
    status = {
        "pid": os.getpid(),
        "clients": len(getattr(trial, "menu_clients", ())),
        "busy": bool(trial.deliveries),
        "pairing": pairing,
    }
    previous, last = getattr(trial, "menu_status", (None, -30))
    if status != previous or now - last >= 10:
        try:
            persist(PRIVATE / "menu.json", status)
            trial.menu_status = status, now
        except OSError:
            pass
