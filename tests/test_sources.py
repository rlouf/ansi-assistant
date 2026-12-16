import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from test_assistant import example

from ansi_assistant.runtime import Runtime
from ansi_assistant.workspace import Conflict, Workspace, agent_file


class MarkdownWorkspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.data = base / "private"
        self.project = base / "project"
        self.home = base / "home"
        self.path = self.project / ".ansi/agents/research.md"
        self.path.parent.mkdir(parents=True)
        self.global_file = self.home / ".ansi/agents/research.md"
        self.global_file.parent.mkdir(parents=True)
        self.source = """---
name: Researcher
model: local
enabled: true
schedules:
  - cron: "0 9 * * 1-5"
    timezone: Europe/Paris
---
Review papers.
"""

    def open(self, live=False):
        app = Workspace(
            self.data,
            "ansi" if live else None,
            project=self.project,
            personal=self.home,
        )
        if live:
            app.runtime = Mock(spec=Runtime)
        app.reopen()
        return app

    def test_external_live_requires_approval_even_after_restart(self):
        self.path.write_text(self.source)
        app = self.open(True)
        (agent,) = app.refresh()["agents"]
        self.assertEqual(agent["time"], "09:00")
        self.assertFalse(agent["enabled"])
        app.runtime.check_model.assert_not_called()
        app.runtime.activate.assert_called_once_with(set())
        with self.assertRaisesRegex(ValueError, "approve"):
            app.commit([dict(agent, enabled=True)])
        app.commit([dict(agent, enabled=True)], approved=True)
        self.assertEqual(self.path.read_text(), self.source)
        self.assertTrue(self.open(True).state["agents"][0]["enabled"])
        self.path.write_text(self.source.replace("Review", "Compare"))
        reopened = self.open(True)
        self.assertFalse(reopened.state["agents"][0]["enabled"])
        reopened.runtime.activate.assert_called_once_with(set())

    def test_ui_local_override_and_history(self):
        self.global_file.write_text(self.source)
        app = self.open()
        self.assertEqual(app.snapshot()["globalAgents"], ["research"])
        (agent,) = app.state["agents"]
        app.commit(
            [
                dict(
                    agent,
                    instructions="Project only",
                    notes="private",
                    messages=[{"q": "Q", "a": "A"}],
                )
            ]
        )
        self.assertEqual(self.global_file.read_text(), self.source)
        self.assertIn("Project only", self.path.read_text())
        self.assertNotIn("private", self.path.read_text())
        self.path.unlink()
        self.assertEqual(app.refresh()["agents"][0]["instructions"], "Review papers.")
        self.global_file.unlink()
        self.assertEqual(app.refresh()["agents"], [])
        self.path.write_text(self.source)
        (restored,) = self.open().state["agents"]
        self.assertEqual(restored["notes"], "private")
        self.assertEqual(restored["messages"][0]["a"], "A")

    def test_invalid_or_concurrent_edit_never_overwritten(self):
        app = self.open()
        app.commit([example()])
        self.path.write_text("---\nunknown: true\n---\nBad")
        self.assertIn("research.md", app.refresh()["syncError"])
        with self.assertRaises(Conflict):
            app.check_revision({"revision": 1})
        self.path.write_text(self.source)
        with self.assertRaises(Conflict):
            app.check_revision({"revision": 1})
        self.assertIsNone(app.refresh()["syncError"])
        self.assertEqual(self.path.read_text(), self.source)
        self.path.unlink()
        self.path.symlink_to(app.file)
        self.assertIn("regular file", app.refresh()["syncError"])

    def test_rollback_and_private_state(self):
        app = self.open(True)
        agent = dict(example(), model="local")
        app.commit([agent], approved=True)
        self.assertEqual(self.path.read_text(), agent_file(agent))
        app.runtime.activate.side_effect = [ValueError("failed"), None]
        with self.assertRaisesRegex(ValueError, "failed"):
            app.commit([dict(agent, instructions="Revised")], approved=True)
        self.assertEqual(self.path.read_text(), agent_file(agent))
        self.assertNotIn("instructions", json.loads(app.file.read_text())["agents"][0])

    def test_legacy_copy_once(self):
        Workspace(self.data).commit([example()])
        self.open()
        self.assertEqual(self.path.read_text(), agent_file(example()))
        self.path.unlink()
        self.assertEqual(self.open().state["agents"], [])
