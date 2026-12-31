"""A clean installation has no implicit grant or history."""

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from t32x import menu_status, native_runtime
from t32x.guard import Hold, read


class StatusTests(unittest.TestCase):
    def test_current_authorization_only(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "userdata").mkdir()
            db = sqlite3.connect(home / "userdata/statev2.sqlite")
            try:
                db.execute(
                    "CREATE TABLE auth_sessions(session_id,client_label,client_ip_address,"
                    "scopes,client_device_type,method,expires_at,revoked_at)"
                )
                db.execute(
                    "INSERT INTO auth_sessions VALUES ('one','app','127.0.0.1','[]',"
                    "'desktop','dpop-access-token','2099-01-01',NULL)"
                )
                db.commit()
                self.assertEqual(
                    native_runtime.active_sessions(home)[0]["sessionId"], "one"
                )
                db.execute("UPDATE auth_sessions SET expires_at='invalid'")
                db.commit()
                with self.assertRaises(Hold):
                    native_runtime.active_sessions(home)
                db.execute("UPDATE auth_sessions SET revoked_at='now'")
                db.commit()
                self.assertFalse(native_runtime.active_sessions(home))
            finally:
                db.close()

    def test_only_numbers_and_booleans_reach_the_menu(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(menu_status, "PRIVATE", Path(tmp)),
        ):
            trial = SimpleNamespace(menu_clients={"client"}, deliveries=["sample text"])
            menu_status.report(trial)
            result = read(Path(tmp) / "menu.json")
            self.assertEqual(set(result), {"pid", "clients", "busy", "pairing"})
            self.assertTrue(all(type(v) in (int, bool) for v in result.values()))
            trial.menu_clients.clear()
            trial.deliveries.clear()
            menu_status.report(trial)
            self.assertEqual(read(Path(tmp) / "menu.json")["clients"], 0)
