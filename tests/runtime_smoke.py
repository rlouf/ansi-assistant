"""Run ansi itself, with no user profile, VM, external endpoint or credentials."""

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from test_assistant import example

from ansi_assistant.install import find_cli
from ansi_assistant.onboarding import login
from ansi_assistant.server import LoopbackServer
from ansi_assistant.workspace import Workspace


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = json.dumps(body["messages"])
        self.server.requests.append(messages)
        reply = (
            "I remember Marigold."
            if "Marigold" in messages
            else "A fresh conversation."
        )
        streaming = body.get("stream")
        data = {
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "delta" if streaming else "message": {
                        "role": "assistant",
                        "content": reply,
                    },
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        }
        self.send_response(200)
        self.send_header(
            "Content-Type", "text/event-stream" if streaming else "application/json"
        )
        self.end_headers()
        payload = json.dumps(data)
        if streaming:
            payload = "data: " + payload + "\n\ndata: [DONE]\n\n"
        self.wfile.write(payload.encode())

    def log_message(self, *args):
        pass


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        env = patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "PATH": os.environ["PATH"],
                # Keep the scripted integration tests independent of VM availability.
                "ANSI_SHELL_CONTROLLER": "/usr/bin/false"
                if Path("/usr/bin/false").exists()
                else "/bin/false",
            },
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        self.endpoint = LoopbackServer(0, Endpoint)
        self.endpoint.requests = []
        self.addCleanup(self.endpoint.server_close)
        threading.Thread(target=self.endpoint.serve_forever, daemon=True).start()
        self.addCleanup(self.endpoint.shutdown)
        (self.home / ".ansi").mkdir()
        (self.home / ".ansi/models.toml").write_text(
            '[[models]]\nname="unselected"\nmodel="other"\ndefault=true\nurl="http://127.0.0.1:1/v1/chat/completions"\n'
            '[[models]]\nname="private.test"\nmodel="scripted"\ndefault=false\n'
            f'url="http://127.0.0.1:{self.endpoint.server_port}/v1/chat/completions"\n'
        )
        self.app = Workspace(
            self.home / "live",
            find_cli(),
            project=self.home / "project",
        )
        self.addCleanup(lambda: self.app.runtime.stop())

    def ask(self, slug, message):
        self.app.chat(
            {"revision": self.app.state["revision"], "id": slug, "prompt": message}
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with self.app.lock:
                snapshot = self.app.refresh()
            if not snapshot["busy"]:
                self.assertIsNone(snapshot["error"])
                return next(a for a in snapshot["agents"] if a["id"] == slug)
            time.sleep(0.05)
        self.fail("Timed out waiting for an answer")

    def test_compatible_profile_keeps_default(self):
        with (
            patch(
                "builtins.input",
                side_effect=[
                    "compatible",
                    "server",
                    "model",
                    f"http://127.0.0.1:{self.endpoint.server_port}",
                    "quit",
                ],
            ),
            patch("getpass.getpass", return_value="local-test-key"),
        ):
            login(find_cli())
        profiles = {p["name"]: p for p in self.app.runtime.profiles()}
        self.assertTrue(profiles["unselected"]["default"])
        self.assertTrue(profiles["server"]["ready"])
        self.assertNotIn("local-test-key", json.dumps(profiles))

    def test_markdown_activation(self):
        path = self.home / "project/.ansi/agents/helper.md"
        path.parent.mkdir(parents=True)
        path.write_text("---\nname: Helper\nmodel: private.test\n---\nHelp me.")
        self.app.reopen()
        (agent,) = self.app.refresh()["agents"]
        self.assertFalse(agent["enabled"])
        self.assertFalse(self.endpoint.requests)
        self.app.commit([dict(agent, enabled=True)], approved=True)
        self.assertTrue(self.app.runtime.status())
        self.ask("helper", "Hello")
        path.write_text(path.read_text().replace("Help me.", "Changed."))
        self.assertFalse(self.app.refresh()["agents"][0]["enabled"])
        self.assertFalse(self.app.runtime.status())

    def test_private_conversations_and_runtime_restart(self):
        a = dict(example(), model="private.test", schedule="off")
        b = dict(a, id="other", name="Another")
        self.assertEqual(self.endpoint.requests, [])
        self.app.commit([a, b], approved=True)
        self.assertTrue(self.endpoint.requests)
        self.assertTrue(all("Reply with ready." in m for m in self.endpoint.requests))
        first = self.ask(a["id"], "Project Marigold")
        second = self.ask(b["id"], "Do you remember?")
        self.assertEqual(second["messages"][-1]["a"], "A fresh conversation.")
        self.app.runtime.stop()
        self.app = Workspace(
            self.home / "live",
            find_cli(),
            project=self.home / "project",
        )
        self.app.reopen()
        again = self.ask(a["id"], "Which project?")
        self.assertEqual(again["session"], first["session"])
        self.assertEqual(again["messages"][-1]["a"], "I remember Marigold.")
        self.assertEqual(len(again["messages"]), 2)
        self.assertNotEqual(second["session"], again["session"])
        self.app.commit([dict(again, enabled=False), second])
        self.app.commit([dict(again, enabled=False)])
        self.assertFalse(self.app.runtime.status())
        self.app.commit([again], approved=True)
        self.assertTrue(self.app.runtime.status())
        self.assertFalse((self.home / ".ansi/ansi.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
