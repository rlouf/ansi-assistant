import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_assistant import example

from ansi_assistant import install, onboarding, service
from ansi_assistant.journal import checkpoint
from ansi_assistant.runtime import Runtime
from ansi_assistant.workspace import Workspace


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            {"HOME": tmp.name, "CODEX_HOME": tmp.name, "PATH": "/usr/bin:/bin"},
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)

    def test_lease_without_endpoint_is_transient_only_on_startup(self):
        runtime = Runtime("ansi", self.root)
        with patch.object(
            runtime, "run", return_value=Mock(stdout='{"status":"degraded"}')
        ) as run:
            self.assertFalse(runtime.status(starting=True))
            with self.assertRaises(ValueError):
                runtime.status()
            run.return_value.stdout = '{"status":"degraded","project_root":"/other"}'
            with self.assertRaises(ValueError):
                runtime.status(starting=True)

    def test_platform_checks(self):
        with (
            patch.object(install, "target", return_value="aarch64-unknown-linux-gnu"),
            patch("shutil.which", return_value="/bin/qemu-system-aarch64"),
            patch.object(install, "check_kvm"),
            patch("subprocess.run", return_value=Mock(stdout=os.fsencode(self.root))),
        ):
            with self.assertRaisesRegex(ValueError, "ipxe-qemu"):
                install.check_host()
            (self.root / "efi-virtio.rom").touch()
            install.check_host()
        with (
            patch.object(install, "target", return_value="aarch64-apple-darwin"),
            patch("shutil.which", return_value="vfkit"),
            patch("subprocess.run", return_value=Mock(stdout=b"0")),
            self.assertRaisesRegex(ValueError, "Hardware virtualization"),
        ):
            install.check_host()

    def test_kvm_device_api(self):
        with patch("builtins.open"), patch("fcntl.ioctl", return_value=11) as call:
            with self.assertRaisesRegex(ValueError, "API"):
                install.check_kvm()
            call.return_value = 12
            install.check_kvm()

    def test_codex_and_local_models(self):
        auth = self.root / "auth.json"
        auth.write_text('{"OPENAI_API_KEY":"fake"}')
        self.assertFalse(onboarding.codex_available())
        auth.write_text('{"tokens":{"access_token":"fake"}}')
        self.assertTrue(onboarding.codex_available())
        for url in (
            "http://example.com",
            "https://key@host",
            "https://host?key=test",
            "https://host/#private",
            "https://host\\bad",
        ):
            with self.assertRaises(ValueError):
                onboarding.endpoint(url)
        self.assertEqual(
            onboarding.endpoint("http://[::1]:8000"),
            "http://[::1]:8000/v1/chat/completions",
        )
        with (
            patch(
                "builtins.input",
                side_effect=["compatible", "server", "model", "https://example.com/v1"],
            ),
            patch("getpass.getpass", return_value="secret"),
            patch("subprocess.run") as run,
        ):
            onboarding.login("ansi")
            self.assertNotIn("secret", str(run.call_args.args))
            self.assertEqual(run.call_args.kwargs["input"], "secret\n")

    def test_service_preflight_and_paths(self):
        project = self.root / "project %n $HOME"
        unit = service.unit_path(self.root)
        with (
            patch("sys.platform", "linux"),
            patch("shutil.which", return_value="/bin/tool"),
            patch("subprocess.run", return_value=Mock(returncode=1)) as run,
            patch("subprocess.check_output", return_value="yes"),
            patch.dict(os.environ, {"OPENAI_API_KEY": "secret"}),
        ):
            with self.assertRaisesRegex(ValueError, "preflight"):
                service.enable(project, self.root, 3785)
            self.assertFalse(unit.exists())
            run.return_value.returncode = 0
            service.enable(project, self.root, 3785)
            self.assertIn("project %%n $$HOME", unit.read_text())
            self.assertIn("--background", unit.read_text())
            self.assertNotIn("secret", unit.read_text())
            self.assertNotIn("secret", str(run.call_args_list))
            service.disable(self.root)
            self.assertFalse(unit.exists())
            unit.write_text("custom")
            with self.assertRaisesRegex(ValueError, "unrelated"):
                service.disable(self.root)

    def test_rollback_and_missing_store(self):
        db = self.root / "sessions.sqlite"
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        conn.execute(
            "CREATE TABLE journal_entries(cursor INTEGER PRIMARY KEY, entry_address BLOB)"
        )
        conn.execute("INSERT INTO journal_entries VALUES(1,x'1234')")
        conn.commit()
        first = checkpoint(db)
        conn.execute("UPDATE journal_entries SET entry_address=x'4321'")
        conn.commit()
        with self.assertRaisesRegex(ValueError, "mismatched"):
            checkpoint(db, first)
        db.rename(self.root / "saved")
        with self.assertRaisesRegex(ValueError, "missing"):
            checkpoint(db, first)
        self.assertFalse(db.exists())

    def reserved(self):
        app = Workspace(self.root, "ansi")
        app.runtime = Mock(spec=Runtime)
        app.commit([dict(example(), model="local", schedule="off")], approved=True)
        app.runtime.profiles.return_value = [{"name": "local", "ready": True}]
        with patch("ansi_assistant.workspace.threading.Thread"):
            app.chat({"revision": 1, "id": "research", "prompt": "original"})
        app.worker = None
        app.runtime.sessions.return_value = []
        return app

    def test_missing_session_reappears_once(self):
        app = self.reserved()
        snap = app.refresh()
        self.assertTrue(snap["busy"])
        self.assertIn("missing", snap["syncError"])
        row = {
            "name": snap["agents"][0]["session"],
            "id": "test",
            "agent": "research",
            "turns": 1,
            "status": "completed",
        }
        app.runtime.sessions.return_value = [row]
        app.runtime.read_turn.return_value = {"q": "other", "a": "result"}
        self.assertTrue(app.refresh()["busy"])
        app.runtime.read_turn.return_value = {"q": "original", "a": "result"}
        self.assertFalse(app.refresh()["busy"])
        self.assertEqual(len(app.refresh()["agents"][0]["messages"]), 1)
        app.runtime.turn.assert_not_called()

    def test_stalled_work_needs_explicit_resolution(self):
        app = self.reserved()
        with self.assertRaises(ValueError):
            app.dismiss()
        app.state["pending"]["progress"] = 0
        self.assertTrue(app.refresh()["stalled"])
        self.assertFalse(app.dismiss()["busy"])
        app.runtime.turn.assert_not_called()
