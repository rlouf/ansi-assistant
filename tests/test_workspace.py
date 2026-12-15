import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_assistant import example

from ansi_assistant.runtime import Runtime
from ansi_assistant.workspace import Conflict, Workspace, validate


class LiveWorkspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Workspace(self.root, "ansi")
        self.runtime = self.app.runtime = Mock(spec=Runtime)
        self.agent = dict(example(), model="local", schedule="off")
        self.path = self.app.defs / "research.md"

    def test_chat_only_requires_a_system_controller(self):
        with patch("ansi_assistant.runtime.shutil.which") as which:
            which.return_value = "/usr/bin/false"
            runtime = Runtime("ansi", self.root, chat_only=True)
            which.assert_called_once_with("false", path="/usr/bin:/bin")
            self.assertEqual(runtime.env["ANSI_SHELL_CONTROLLER"], "/usr/bin/false")
            which.return_value = None
            with self.assertRaisesRegex(ValueError, "Chat-only mode requires"):
                Runtime("ansi", self.root, chat_only=True)

    def test_live_requires_approval_and_never_grants_plugins(self):
        with self.assertRaisesRegex(ValueError, "approve"):
            self.app.commit([self.agent])
        for option in ("calendar", "telegram"):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.app.commit([dict(self.agent, **{option: True})], approved=True)
        self.runtime.check_model.assert_not_called()
        self.assertFalse(self.path.exists())
        self.app.commit([self.agent], approved=True)
        self.runtime.check_model.assert_called_once_with("local")
        self.assertNotIn("plugins:", self.path.read_text())

    def test_rollback_two_files_and_preserve_unmanaged_edits(self):
        self.app.commit([self.agent], approved=True)
        initial = self.app.file.read_bytes(), self.path.read_bytes()
        new = dict(self.agent, id="other", name="Other")
        edits = [dict(self.agent, instructions="Revised"), new]
        self.runtime.activate.side_effect = [ValueError("Reload failed"), None]
        with self.assertRaisesRegex(ValueError, "Reload failed"):
            self.app.commit(edits, approved=True)
        self.assertEqual(initial, (self.app.file.read_bytes(), self.path.read_bytes()))
        self.assertFalse((self.app.defs / "other.md").exists())
        self.path.write_text("external")
        with self.assertRaisesRegex(ValueError, "outside Assistant"):
            self.app.commit(edits, approved=True)
        self.assertEqual(self.path.read_text(), "external")

    def test_failed_validation_and_model_check_preserve_draft(self):
        for method in (self.runtime.validate, self.runtime.check_model):
            method.side_effect = ValueError("unavailable")
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.app.commit([self.agent], approved=True)
            method.side_effect = None
            self.assertEqual(self.app.state["revision"], 0)
            self.assertFalse(self.path.exists())
        self.runtime.activate.assert_not_called()

    def test_workspace_mode_is_pinned_and_revision_checked(self):
        for cli, chat in ((None, False), ("ansi", True)):
            with self.assertRaisesRegex(ValueError, "another workspace mode"):
                Workspace(self.root, cli, chat_only=chat)
        self.app.commit([self.agent], approved=True)
        with self.assertRaises(Conflict):
            self.app.chat({"revision": 0})
        self.assertEqual(self.app.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_reject_duplicate_name_and_reserved_slug(self):
        for other in (
            dict(self.agent, id="second", name="RESEARCH PARTNER"),
            dict(self.agent, id="interactive"),
        ):
            with self.assertRaises(ValueError):
                validate([self.agent, other])

    def test_live_state_cannot_inject_history_or_session(self):
        forged = dict(self.agent, session="assistant-" + "1" * 24, seen=42)
        self.app.commit([forged], approved=True)
        self.assertNotIn("session", self.app.state["agents"][0])
        with self.assertRaisesRegex(ValueError, "history"):
            self.app.commit([dict(self.agent, messages=[{"q": "?", "a": "forged"}])])

    def test_restart_reconciles_pending_exactly_once(self):
        self.app.commit([self.agent], approved=True)
        self.runtime.profiles.return_value = [{"name": "local", "ready": True}]
        request = {"revision": 1, "id": "research", "prompt": "hello"}
        with patch("ansi_assistant.workspace.threading.Thread"):
            data = self.app.chat(request)
        with self.assertRaises(Conflict):
            self.app.chat(request)
        name = data["agents"][0]["session"]
        reopened = Workspace(self.root, "ansi")
        reopened.runtime = self.runtime
        row = {
            "id": "session-1",
            "name": name,
            "agent": "research",
            "turns": 1,
            "status": "running",
        }
        self.runtime.sessions.return_value = [row]
        self.assertTrue(reopened.refresh()["busy"])
        reopened.cancel()
        self.runtime.cancel.assert_called_once_with(name)
        row["status"] = "completed"
        self.runtime.read_turn.return_value = {"q": "hello", "a": "hi"}
        self.assertFalse(reopened.refresh()["busy"])
        self.assertEqual(len(reopened.refresh()["agents"][0]["messages"]), 1)
        self.runtime.turn.assert_not_called()
        reopened.commit(
            [dict(reopened.state["agents"][0], instructions="New")], approved=True
        )
        self.assertNotIn("session", reopened.state["agents"][0])
        self.assertEqual(len(reopened.state["agents"][0]["messages"]), 1)

    def test_profiles_strip_credentials(self):
        runtime = Runtime("ansi", self.root)
        with patch.object(
            runtime,
            "inspect",
            return_value=[
                {
                    "name": "my.model",
                    "default": True,
                    "url": "private",
                    "auth": {"ready": True, "detail": "private"},
                }
            ],
        ):
            self.assertNotIn("private", json.dumps(runtime.profiles()))
            with patch.object(runtime, "run") as call:
                call.return_value.returncode = 1
                with self.assertRaisesRegex(ValueError, "Could not verify"):
                    runtime.check_model("my.model")
                call.assert_called_once_with(
                    "models", "doctor", "my.model", "--json", timeout=60
                )

    def test_workspace_reopens_when_model_is_unavailable(self):
        self.app.commit([self.agent], approved=True)
        self.runtime.activate.side_effect = ValueError("Offline")
        self.app.reopen()
        self.assertIn("restart", self.app.snapshot()["startupError"])
        self.assertEqual(self.app.state["agents"], [self.agent])

    def test_runs_are_scoped_to_the_scheduler_and_agent(self):
        runtime = Runtime("ansi", self.root)
        event = {
            "type": "agent.research.scheduled",
            "source": "ansi:scheduler",
            "id": "scheduler_1",
            "payload": {"timestamp": "2026-03-29T08:30:00+02:00"},
        }
        result = Mock(returncode=0, stdout=json.dumps(event))
        row = {
            "agent": "research",
            "id": "agent/research/scheduler_1",
            "turns": 1,
            "status": "completed",
        }
        with (
            patch.object(runtime, "run", return_value=result),
            patch.object(runtime, "sessions", return_value=[row]),
            patch.object(runtime, "read_turn", return_value={"a": "brief"}) as read,
        ):
            self.assertEqual(runtime.runs("research")[0]["reply"], "brief")
            self.assertFalse(runtime.runs("another"))
            read.assert_called_once_with(row["id"], 1)
