"""The paired desktop library. All deliveries and clients here are local fixtures."""

import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch
from uuid import uuid4

from t32x import (
    catalogue,
    library,
    library_chat,
    library_link,
    native_link,
    new_chat,
    original_view,
    sharing,
    transcript,
)
from t32x import desktop_delivery as delivery
from t32x.guard import Hold, persist, read


def fixture():
    target = {
        "native": str(uuid4()),
        "title": "Builder",
        "root": "/example",
        "name": "Project",
        "project": str(uuid4()),
        "model": "model",
        "effort": "low",
        "base": None,
    }
    target["assigned"] = target["project"]
    a = {"id": "u", "type": "userMessage", "content": [{"type": "text", "text": "One"}]}
    b = {"id": "a", "type": "agentMessage", "phase": "final_answer", "text": "Two"}
    turn = {
        "id": str(uuid4()),
        "startedAt": 5,
        "completedAt": 10,
        "status": "completed",
        "itemsView": "summary",
        "items": [a, b],
    }
    return target, [turn]


def example_view():
    target, turns = fixture()
    texts = [
        {
            "user": i == 0,
            "text": original_view.body(item),
            "turn": turns[0]["id"],
            "id": item["id"],
            "time": 5 + i,
            "client": None,
        }
        for i, item in enumerate(turns[0]["items"])
    ]
    return original_view.Display(target, turns, texts, "instance")


def message(view):
    return {
        "type": "message.dispatch",
        "createdBy": "user",
        "creationSource": "web",
        "commandId": str(uuid4()),
        "messageId": str(uuid4()),
        "threadId": view.key,
        "modelSelection": view.model,
        "attachments": [],
        "deliveryIntent": "auto",
        "dispatchMode": {"type": "start_immediately"},
        "text": "A synthetic message",
    }


def uid():
    return str(uuid4())


def launch_payload():
    return {
        "threadId": uid(),
        "projectId": uid(),
        "commandId": uid(),
        "title": "New thread",
        "generateTitle": True,
        "workspaceStrategy": {"type": "root", "branch": "main"},
        "modelSelection": {
            "instanceId": "codex",
            "model": "sample",
            "options": [{"id": "reasoningEffort", "value": "low"}],
        },
        "initialMessage": {
            "messageId": uid(),
            "text": "First message",
            "attachments": [],
        },
        "runtimeMode": "full-access",
        "interactionMode": "default",
        "creationSource": "web",
    }


class Catalogue(unittest.TestCase):
    def test_group_only_the_verified_pair_without_moving_any_threads(self):
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        db = folder / "test.sqlite"
        (folder / ".git").mkdir()
        (folder / ".git/config").touch()
        project, local = uid(), uid()
        scope = {
            "original": {"project": project, "root": str(folder), "name": "NewName"},
            "preserved": {"project": local, "archived": True},
        }
        with sqlite3.connect(db) as c:
            c.execute(
                "create table projection_projects(project_id,workspace_root,archived_at,deleted_at)"
            )
            c.execute(
                "insert into projection_projects values (?,?,null,null)",
                (local, str(folder)),
            )
        c.close()
        with patch("subprocess.run") as git:
            git.return_value.stdout = "https://github.com/Owner/NewName.git\n"
            identity = catalogue.paired_repository(scope, db)
            self.assertEqual(identity["canonicalKey"], "github.com/owner/newname")
            self.assertEqual(identity["rootPath"], str(folder))
            for stale in [
                dict(scope, preserved=None),
                dict(scope, preserved={"project": uid(), "archived": True}),
                dict(scope, original=dict(scope["original"], root=str(folder.parent))),
            ]:
                self.assertIsNone(catalogue.paired_repository(stale, db))
            for url in [
                "https://private@github.com/o/NewName.git",
                "https://github.com/o/Other.git",
            ]:
                git.return_value.stdout = url
                (folder / ".git/config").write_text(url)
                self.assertIsNone(catalogue.paired_repository(scope, db))

    def test_remote_in_progress_turn_cannot_enter_finished_history_or_receive_a_send(
        self,
    ):
        key, turn = uid(), uid()
        revision = ((turn, "inProgress", 4, None), (3, 4))
        client = Mock()
        client.call.return_value = {
            "data": [
                {
                    "id": turn,
                    "status": "interrupted",
                    "itemsView": "summary",
                    "startedAt": 5,
                }
            ]
        }
        with patch.object(transcript, "revision", return_value=revision):
            turns, texts, history, active, _ = transcript.capture(client, key)
            self.assertEqual((turns, texts, history), ([], [], []))
            self.assertEqual(active["id"], turn)
            with self.assertRaises(Hold):
                delivery.idle(client, {"native": key})
            client.call.assert_called_once()

    def test_different_live_turn_defers_the_read(self):
        client = Mock()
        client.call.return_value = {"data": [{"id": uid(), "status": "completed"}]}
        with self.assertRaises(Hold):
            transcript.completed(client, uid(), writer_turn=uid())

    def test_unique_project_ids_even_when_roots_are_shared(self):
        saved = {
            i: {"id": i, "rootPaths": ["/same"], "name": "Same"}
            for i in ["one", "two", "g-p-skip"]
        }
        ids = {"one": "a", "two": "b", "g-p-skip": "c"}
        native = {
            i: {"id": i, "name": "Same", "roots": [{"path": "/same"}]} for i in "abc"
        }
        groups = catalogue.projects(saved, ids, native)
        self.assertEqual(set(groups), {"a", "b"})
        row = {"id": "k", "projectId": None}
        state = {"k": {"projectKind": "local", "projectId": "one"}}
        self.assertIs(catalogue.membership(row, groups, state, {}), groups["a"])
        self.assertIsNone(catalogue.membership(row, groups, state, {"k": "remote"}))
        self.assertIsNone(
            catalogue.membership(dict(row, projectId="b"), groups, state, {})
        )
        self.assertIsNone(catalogue.membership(row, groups, {}, {}))
        self.assertFalse(catalogue.projects(saved, dict(ids, two="a"), native))
        native["b"]["roots"] = [{"path": "/another"}]
        self.assertEqual(set(catalogue.projects(saved, ids, native)), {"a"})

    def test_discovery_records_listings_and_desktop_separately(self):
        view = example_view()
        row = dict(view.target, desktop="saved", source="vscode")
        expected = {
            "project": row["project"],
            "title": sharing.digest(row["title"]),
            "source": row["source"],
        }
        result = {
            "id": view.key,
            "name": row["title"],
            "source": "vscode",
            "preview": "Real",
            "modelProvider": "openai",
            "projectId": row["project"],
        }
        client = Mock()
        client.call.side_effect = [{"data": [result]}, {"data": []}]
        with patch.object(catalogue, "desktop", return_value=({}, {}, {}, {})):
            status = catalogue.discovery(client, row, expected)
        self.assertTrue(status["native"] and status["database"] and status["source"])
        self.assertFalse(status["desktop"] or status["ordinary"])
        self.assertEqual(status["phone"], "unconfirmed")

    def test_scan_suppresses_imports_trial_and_ineligible_sources(self):
        trial, other, visible, blocked = uid(), uid(), uid(), uid()
        t = {
            "id": visible,
            "source": "vscode",
            "preview": "one",
            "ephemeral": False,
            "name": "Test",
            "modelProvider": "openai",
            "model": "sample",
            "reasoningEffort": "low",
            "projectId": None,
            "createdAt": 5,
            "updatedAt": 10,
            "cwd": "/",
        }
        data = [
            t,
            dict(t, id=trial),
            dict(t, id=blocked),
            dict(t, id=other, source="unknown"),
            dict(t, id=uid(), attachedToThreadId=visible),
            dict(t, id=uid(), modelProvider="different"),
            dict(t, id=uid(), preview=" "),
        ]
        with (
            patch.object(catalogue, "desktop", return_value=({}, {}, {}, {})),
            patch.object(catalogue, "imported", return_value={blocked}),
            patch.object(catalogue.existing, "pages", side_effect=[[], data]),
        ):
            _, rows = catalogue.scan(
                Mock(), {"nativeProject": uid()}, {"native": trial}
            )
        self.assertEqual(list(rows), [visible])

    def test_history_change_during_read_is_not_displayed(self):
        with (
            patch.object(transcript, "revision", side_effect=[((), (1,)), ((), (2,))]),
            patch.object(transcript, "completed", return_value=([], None)),
            self.assertRaises(Hold),
        ):
            transcript.capture(Mock(), uid())


class NewThread(unittest.TestCase):
    def test_first_input_only_and_one_title_marker(self):
        p = launch_payload()
        self.assertEqual(new_chat.parse(p, "codex")["text"], "First message")
        marker = "*\u2060 "
        self.assertEqual(new_chat.title(p, marker), marker + "First message")
        for title in ["* First message", marker + "First message"]:
            self.assertEqual(
                new_chat.title(dict(p, generateTitle=False, title=title), marker),
                marker + "First message",
            )
        for changes in [
            {"creationSource": "mcp"},
            {"interactionMode": "plan"},
            {"workspaceStrategy": {"type": "worktree"}},
            {"threadId": p["commandId"]},
            {"initialMessage": dict(p["initialMessage"], attachments=["file"])},
            {"modelSelection": dict(p["modelSelection"], instanceId="other")},
        ]:
            with self.assertRaises(Hold):
                new_chat.parse(dict(p, **changes), "codex")

    def test_release_after_unexpected_project_does_not_start_a_turn(self):
        key = uid()
        client = Mock()
        client.call.side_effect = [{"thread": {"id": key, "projectId": "other"}}, {}]
        seen = []
        with self.assertRaises(Hold):
            new_chat.allocate(
                client,
                {"root": "/", "project": "p"},
                "demo",
                ("model", "low"),
                "approval-required",
                seen.append,
            )
        self.assertEqual(seen, [key])
        self.assertEqual(
            [c.args[0] for c in client.call.call_args_list],
            ["thread/start", "thread/unsubscribe"],
        )
        self.assertEqual(
            client.call.call_args_list[0].args[1]["approvalPolicy"], "on-request"
        )

    def test_conflicting_replay_cannot_create_a_second_chat(self):
        p = launch_payload()
        folder = Path(self.enterContext(TemporaryDirectory()))
        lib = MagicMock(folder=folder, cfg={"instance": "codex"}, binding="paired")
        persist(folder / ("draft-" + p["threadId"] + ".json"), {"request": "changed"})
        with patch.object(new_chat, "gate"), patch.object(new_chat, "Client") as client:
            with self.assertRaises(Hold):
                new_chat.launch(lib, p, None, None)
            client.return_value.__enter__.return_value.call.assert_not_called()

    def test_dormant_delivery_only_wakes_the_verified_desktop(self):
        key = uid()
        with (
            patch.object(delivery, "desktop", return_value=42),
            patch.object(delivery.subprocess, "run") as run,
        ):
            with self.assertRaises(Hold):
                delivery.wake(key, {"desktop": 43})
            run.assert_not_called()
            delivery.wake(key, {"desktop": 42})
            self.assertEqual(run.call_args.args[0][-1], "codex://threads/wake/" + key)
            self.assertEqual(len(run.call_args.args[0]), 5)


class LibraryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        cfg = {
            "environment": "local",
            "nativeProject": uid(),
            "t3Project": uid(),
            "instance": "instance",
        }
        self.trial = SimpleNamespace(
            cfg=cfg,
            pair={"native": uid(), "t3": uid()},
            deliveries=set(),
            verify=Mock(),
            session="session",
        )
        access = self.folder / "access.json"
        self.enterContext(patch.object(library.selected, "ACCESS", access))
        persist(access, {"identity": "original"})
        grant = self.folder / "grant.json"
        persist(
            grant,
            {
                "mode": "desktop-user-existing-access",
                "pairing": sharing.digest(read(access)),
                "environment": "local",
                "marker": "",
            },
        )
        self.lib = library.Library(self.trial, grant, self.folder)
        self.trial.library = self.lib
        self.view = example_view()
        row = self.view.target
        row.update(
            source="vscode",
            desktop="desktop",
            created=1,
            updated=5,
            recency=5,
            cwd="/",
            runtime="full-access",
            shell=row["project"],
        )
        self.lib.groups[row["project"]] = row
        self.lib.entries[self.view.key] = row
        self.lib.refresh = Mock(side_effect=lambda: self.lib.revision)
        self.out = AsyncMock()
        self.out.closed = False
        self.link = library_link.LibraryConnection(
            self.trial,
            self.out,
            AsyncMock(),
            selected=Mock(key=uid()),
            peer=("127.0.0.1", 9),
        )

    def test_paired_desktop_required_and_binding_cannot_move(self):
        with (
            patch.object(library.selected, "desktop_peer", return_value=False),
            self.assertRaises(Hold),
        ):
            self.lib.authorize(None, None)
        persist(self.folder / "access.json", {"identity": "other"})
        with self.assertRaises(Hold):
            self.lib.check_grant()

    def pin(self, project, pinned=True, **extra):
        return {
            "_tag": "Request",
            "id": 72,
            "tag": "projects.mutate",
            "payload": dict(
                type="project.update",
                projectId=project,
                commandId=uid(),
                pinned=pinned,
                **extra,
            ),
        }

    def test_pin_file_changed_externally_is_neither_accepted_nor_overwritten(self):
        self.lib.authorize = Mock()
        pid = self.view.target["project"]
        data = {"pairing": "other", "environment": "local", "pins": {pid: "old"}}
        path = self.folder / "project-pins.json"
        persist(path, data)
        with self.assertRaises(Hold):
            self.lib.pin(self.pin(pid)["payload"], self.link.peer, native_link.PORT)
        self.assertEqual(read(path), data)
        restored = library.Library(self.trial, self.lib.path, self.folder)
        self.assertIsNone(restored.project(pid, self.view.target)["pinnedAt"])

    def grouping_fixture(self):
        source = self.folder / "local.sqlite"
        local = uid()
        (self.folder / "environment-id").write_text(local)
        base = self.folder / "site"
        (base / ".git").mkdir(parents=True)
        (base / ".git/config").touch()
        child = base / "projects" / "Reports"
        child.mkdir(parents=True)
        self.enterContext(patch.object(catalogue.existing, "T3", source))
        git = self.enterContext(patch("subprocess.run"))
        git.return_value.stdout = "https://github.com/Owner/Site.git\n"
        self.lib.groups.clear()
        self.lib.entries.clear()
        links = []
        with sqlite3.connect(source) as c:
            c.execute(
                "create table projection_projects(project_id,title,workspace_root,"
                "archived_at,deleted_at)"
            )
            for path, name, title in [
                (base, "General", "General"),
                (child, "Old", "Reports"),
            ]:
                group = {
                    "project": uid(),
                    "desktop": uid(),
                    "root": str(path),
                    "name": name,
                }
                self.lib.groups[group["project"]] = group
                link = dict(
                    group,
                    display=title,
                    localId=uid(),
                    localTitle=path.name,
                    repository="github.com/owner/site",
                    repositoryRoot=str(base),
                )
                links.append(link)
                c.execute(
                    "insert into projection_projects values (?,?,?,null,null)",
                    (link["localId"], link["localTitle"], link["root"]),
                )
        c.close()
        config = {
            "pairing": self.lib.binding,
            "environment": "local",
            "localEnvironment": local,
            "links": links,
        }
        overrides = {f"{i}:{child}": "repository_path" for i in (local, "local")}
        persist(
            self.folder / "client-settings.json",
            {"sidebarProjectGroupingOverrides": overrides},
        )
        persist(self.folder / "project-groups.json", config)
        return config, overrides

    def displayed_projects(self):
        with (
            patch.object(library, "Client"),
            patch.object(catalogue, "scan", return_value=(self.lib.groups, {})),
        ):
            library.Library.refresh(self.lib, force=True)
        snap = {"snapshot": {}}
        self.lib.shell(snap)
        return snap["snapshot"]["projects"]

    def test_local_pins_group_parent_and_subproject_without_changing_destinations(self):
        config, overrides = self.grouping_fixture()
        parent, child = self.displayed_projects()
        self.assertEqual([parent["title"], child["title"]], ["General", "Reports"])
        self.assertEqual(parent["repositoryIdentity"], child["repositoryIdentity"])
        self.assertEqual(
            parent["repositoryIdentity"]["rootPath"], parent["workspaceRoot"]
        )
        self.assertEqual(child["workspaceRoot"], config["links"][1]["root"])
        self.assertEqual(self.lib.groups[child["id"]]["name"], "Old")
        self.assertEqual(child["id"], config["links"][1]["project"])
        for key in overrides:
            changed = {**overrides, key: "repository"}
            persist(
                self.folder / "client-settings.json",
                {"sidebarProjectGroupingOverrides": changed},
            )
            before = self.lib.revision
            first, second = self.displayed_projects()
            self.assertIsNotNone(first["repositoryIdentity"])
            self.assertIsNone(second["repositoryIdentity"])
            self.assertEqual(second["title"], "Old")
            self.assertGreater(self.lib.revision, before)
            persist(
                self.folder / "client-settings.json",
                {"sidebarProjectGroupingOverrides": overrides},
            )
            self.assertEqual(self.displayed_projects()[1], child)

    def test_grouping_refuses_unrelated_or_changed_projects_and_foreign_pairings(self):
        config, _ = self.grouping_fixture()
        for field in (
            "desktop",
            "project",
            "root",
            "localId",
            "name",
            "repository",
            "localTitle",
        ):
            with self.subTest(field=field):
                altered = dict(config["links"][0], **{field: uid()})
                persist(
                    self.folder / "project-groups.json", dict(config, links=[altered])
                )
                self.assertIsNone(self.displayed_projects()[0]["repositoryIdentity"])
        for field in ("localEnvironment", "environment", "pairing"):
            persist(self.folder / "project-groups.json", dict(config, **{field: uid()}))
            self.assertFalse(
                any(p["repositoryIdentity"] for p in self.displayed_projects())
            )

    async def test_pin_updates_sidebar_and_survives_reconnect_without_editing_project(
        self,
    ):
        self.lib.authorize = Mock()
        pid = self.view.target["project"]
        before = dict(self.lib.groups[pid])
        initial = {
            "ids": [],
            "snapshot": {"projects": [], "threads": [], "snapshotSequence": 2},
        }
        await self.link.add_shell(54, initial)
        request = self.pin(pid)
        self.assertTrue(await self.link.outgoing(request))
        self.lib.authorize.assert_called_with(self.link.peer, native_link.PORT)
        await self.link.refresh_shell()
        sent = [json.loads(call.args[0]) for call in self.out.send_str.await_args_list]
        reply = next(m for m in sent if m["requestId"] == 72)["exit"]
        self.assertEqual(reply["_tag"], "Success")
        project = reply["value"]
        stamp = project["pinnedAt"]
        self.assertTrue(stamp.endswith("Z"))
        self.assertEqual(project["id"], pid)
        self.assertIsNone(project["deletedAt"])
        self.assertEqual(project["scripts"], [])
        self.assertIsNone(project["defaultModelSelection"])
        change = next(m for m in sent if m["requestId"] == 54)["values"][0]
        self.assertEqual(change["snapshot"]["projects"][0]["pinnedAt"], stamp)
        self.assertEqual(change["snapshot"]["snapshotSequence"], 3)
        self.assertTrue(await self.link.outgoing(request))
        self.assertEqual(self.lib.revision, 1)
        restored = library.Library(self.trial, self.lib.path, self.folder)
        restored.groups = self.lib.groups
        snap = {"snapshot": {}}
        restored.shell(snap)
        self.assertEqual(snap["snapshot"]["projects"][0]["pinnedAt"], stamp)
        self.assertTrue(await self.link.outgoing(self.pin(pid, False)))
        snap = {"snapshot": {}}
        self.lib.shell(snap)
        self.assertIsNone(snap["snapshot"]["projects"][0]["pinnedAt"])
        self.assertEqual(self.lib.groups[pid], before)
        self.link.upstream.send_str.assert_not_called()

    async def test_no_project_edits_or_unpaired_pins(self):
        pid = self.view.target["project"]
        self.lib.authorize = Mock(side_effect=Hold("not paired"))
        with self.assertRaisesRegex(Hold, "not paired"):
            await self.link.outgoing(self.pin(pid))
        self.lib.authorize = Mock()
        for q in [
            self.pin(uid()),
            self.pin(pid, 1),
            self.pin(pid, title="Rename"),
            self.pin(pid, archived=True),
            self.pin(pid, scripts=[]),
        ]:
            with self.assertRaises(Hold):
                await self.link.outgoing(q)
        self.assertEqual(self.lib.revision, 0)
        self.assertFalse((self.folder / "project-pins.json").exists())
        self.link.upstream.send_str.assert_not_called()

    async def test_automatic_snapshot_replacement_preserves_numeric_id_and_single_row(
        self,
    ):
        self.assertTrue(callable(self.link.watch_library))
        initial = {
            "kind": "snapshot",
            "ids": [],
            "snapshot": {"projects": [], "threads": [], "snapshotSequence": 2},
        }
        await self.link.add_shell(54, initial)
        self.assertEqual(len(initial["snapshot"]["threads"]), 1)
        await self.link.add_shell(
            54,
            {
                "kind": "snapshot",
                "resolvedRepositoryIdentityRoots": ["/example"],
                "snapshot": {"projects": [], "snapshotSequence": 2},
            },
        )
        self.lib.revision += 1
        await self.link.refresh_shell()
        await self.link.refresh_shell()
        self.out.send_str.assert_awaited_once()
        chunk = json.loads(self.out.send_str.await_args.args[0])
        self.assertEqual(chunk["requestId"], 54)
        self.assertNotIn("resolvedRepositoryIdentityRoots", chunk["values"][0])
        snapshot = chunk["values"][0]["snapshot"]
        self.assertEqual(snapshot["snapshotSequence"], 3)
        self.assertEqual([i["id"] for i in snapshot["threads"]], [self.view.key])
        self.assertEqual(len(snapshot["projects"]), 1)
        self.lib.entries.clear()
        self.lib.revision += 1
        await self.link.refresh_shell()
        self.assertFalse(
            json.loads(self.out.send_str.await_args.args[0])["values"][0]["snapshot"][
                "threads"
            ]
        )

    async def test_draft_route_is_stable_and_never_stored_as_a_second_chat(self):
        alias = uid()
        self.lib.alias(alias, self.view.key)
        chat = Mock()
        chat.current.return_value = self.view
        self.lib.chats[self.view.key] = chat
        req = {
            "_tag": "Request",
            "tag": native_link.SUB,
            "id": 24,
            "payload": {"threadId": alias},
        }
        self.assertTrue(await self.link.outgoing(req))
        projection = json.loads(self.out.send_str.await_args.args[0])["values"][0][
            "projection"
        ]
        self.assertEqual(projection["thread"]["id"], alias)
        self.assertEqual(projection["thread"]["lineage"]["rootThreadId"], alias)
        self.assertTrue(
            all(i["item"]["threadId"] == alias for i in projection["visibleTurnItems"])
        )
        chat.send.return_value = 4
        await self.link.outgoing(
            dict(
                req,
                id=25,
                tag=native_link.DISPATCH,
                payload=dict(message(self.view), threadId=alias),
            )
        )
        self.assertEqual(chat.send.call_args.args[0]["threadId"], self.view.key)
        self.assertTrue(
            await self.link.outgoing({"_tag": "Interrupt", "requestId": 24})
        )
        self.assertFalse(self.link.subscribers)
        self.link.upstream.send_str.assert_not_called()

    async def test_unknown_or_control_requests_do_not_touch_other_threads(self):
        for key, kind in [
            (uid(), "message.dispatch"),
            (self.view.key, "thread.archive"),
        ]:
            with self.assertRaises(Hold):
                await self.link.outgoing(
                    {
                        "_tag": "Request",
                        "tag": native_link.DISPATCH,
                        "id": 5,
                        "payload": {"type": kind, "threadId": key},
                    }
                )
        self.link.upstream.send_str.assert_not_called()

    def test_one_accepted_send_persists_only_fingerprints_and_stops_replays(self):
        chat = self.lib.chat(self.view.key)
        chat.view = self.view
        chat.checkpoint = ["verified history"]
        chat.version = ((), (1,))
        msg = message(self.view)
        self.lib.authorize = Mock()
        self.enterContext(patch.object(library_chat, "gate"))
        server = self.enterContext(
            patch.object(library_chat, "Client")
        ).return_value.__enter__.return_value
        server.call.side_effect = lambda method, p: (
            {"queuedSubmission": dict(p, id="accepted")}
            if method == "thread/queue/add"
            else self.fail(method)
        )
        for owner, name, value in [
            (delivery, "idle", None),
            (delivery, "access", "full-access"),
            (delivery, "owner", {"desktop": 11}),
            (catalogue, "local_state", ("never", "{}", 1)),
            (catalogue, "verify", None),
            (delivery.existing, "no_queue", None),
            (delivery.dq, "waiting", []),
            (transcript, "revision", chat.version),
        ]:
            self.enterContext(patch.object(owner, name, return_value=value))
        with patch.object(delivery, "notify") as notify:
            self.assertEqual(chat.send(msg, 1, None, None, self.trial), 4)
            self.assertEqual(chat.send(msg, 1, None, None, self.trial), 4)
            self.assertEqual(chat.replay(msg, None, None), 4)
            self.assertNotIn(msg["text"], chat.path.read_text())
            with self.assertRaises(Hold):
                chat.send(dict(msg, text="other"), 1, None, None, self.trial)
            notify.assert_called_once()
            server.call.assert_called_once()
            self.assertEqual(
                library_chat.Chat(self.lib, self.view.target).pending()["queued"],
                "accepted",
            )
