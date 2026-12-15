"""Repeatable tests for the standalone app, without credentials or network calls."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansi_assistant.page import page
from ansi_assistant.workspace import Workspace, agent_file, validate


def example():
    return {
        "id": "research",
        "kind": 3,
        "name": "Research partner",
        "instructions": "Review papers.",
        "schedule": "weekdays",
        "time": "09:45",
        "timezone": "Europe/Paris",
        "model": "",
        "notes": "",
        "enabled": True,
        "telegram": False,
        "calendar": False,
        "messages": [],
    }


class TestApp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Workspace(self.root, False)

    def test_create_reopen_edit_remove(self):
        agent = example()
        second = dict(agent, name="Analyst", id="analyst", calendar=True)
        self.app.commit([agent, second])
        first_path = self.app.defs / "research.md"
        self.assertIn('cron: "45 9 * * 1-5"', first_path.read_text())
        self.assertIn('timezone: "Europe/Paris"', first_path.read_text())
        self.assertIn("calendar: [read]", (self.app.defs / "analyst.md").read_text())
        reopened = Workspace(self.root, False)
        self.assertEqual(len(reopened.state["agents"]), 2)
        reopened.commit([dict(agent, enabled=False, notes="For next time")])
        self.assertIn("enabled: false", first_path.read_text())
        self.assertNotIn("For next time", first_path.read_text())
        self.assertFalse((self.app.defs / "analyst.md").exists())
        self.assertEqual(json.loads(self.app.file.read_text())["revision"], 2)

    def test_invalid_changes_leave_state_unchanged(self):
        a = example()
        self.app.commit([a])
        for bad in (
            {"id": "../test"},
            {"time": "24:00"},
            {"model": "a\nadmin"},
            {"name": "  "},
            {"schedule": "often"},
        ):
            with self.assertRaises((ValueError, TypeError)):
                self.app.commit([dict(a, **bad)])
            self.assertEqual(self.app.state["revision"], 1)
        with self.assertRaises(ValueError):
            validate([a, a])
        self.assertFalse((self.app.project / "test.md").exists())

    def test_existing_unmanaged_file_is_preserved(self):
        f = self.app.defs / "research.md"
        f.write_text("original")
        with self.assertRaises(ValueError):
            self.app.commit([example()])
        self.assertEqual(f.read_text(), "original")

    def test_preview_has_no_cli(self):
        with patch("ansi_assistant.runtime.subprocess.run") as call:
            self.app.commit([example()])
            with self.assertRaises(ValueError):
                self.app.chat({"id": "research", "revision": 1, "prompt": "hello"})
            call.assert_not_called()
        self.assertIn(b"const hosted = false", page(False))
        self.assertIn(b"const hosted = true", page())

    def test_live_resume_uses_agent_and_pipes_prompt(self):
        from ansi_assistant.runtime import Runtime

        runtime = Runtime("ansi", self.root)
        session = "assistant-" + "a" * 24
        with patch("ansi_assistant.runtime.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "Reply"
            for resume in (False, True):
                self.assertEqual(
                    runtime.turn("research", session, resume, "--name"), "Reply"
                )
                arguments = run.call_args.args[0]
                self.assertEqual(arguments[3:5], ["--agent", "research"])
                self.assertEqual(arguments[5], "--resume" if resume else "--name")
                self.assertEqual(arguments[-1], "-")
                self.assertEqual(run.call_args.kwargs["input"], "--name")

    def test_agent_display_name_is_quoted(self):
        a = dict(example(), name='Study: "French"')
        self.assertEqual(json.loads(agent_file(a).splitlines()[1][6:]), a["name"])
