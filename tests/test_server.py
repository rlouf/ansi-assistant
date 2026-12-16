"""Use the checkout launcher and a real loopback socket with no model or network dependencies."""

import http.client
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_assistant import example

from ansi_assistant.server import Server

ROOT = Path(__file__).resolve().parents[1]


def launch(data, command="start", *args, check=True):
    args = [
        str(ROOT / "ansi-assistant"),
        command,
        "--data",
        str(data),
        "--project",
        str(data),
        "--no-open",
        *args,
    ]
    try:
        return subprocess.run(
            args,
            env={**os.environ, "HOME": str(data)},
            capture_output=True,
            text=True,
            timeout=15,
            check=check,
        )
    except subprocess.TimeoutExpired as exc:
        # Never print service.json or command output, which contain unlock codes.
        files = sorted(p.name for p in Path(data).iterdir())
        raise AssertionError(
            f"Launcher timed out during {command}. Output received: {bool(exc.output)}. Created files: {files}"
        ) from exc


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


class BindingTest(unittest.TestCase):
    def test_removed_flag_cannot_silently_enable_vm_tools(self):
        with tempfile.TemporaryDirectory() as data:
            result = launch(data, "setup", "--chat-only", check=False)
            self.assertEqual(result.returncode, 2)
            self.assertIn("unrecognized arguments: --chat-only", result.stderr)
            self.assertFalse((Path(data) / "service.json").exists())

    def test_numeric_loopback_never_uses_reverse_dns(self):
        with (
            patch(
                "socket.getfqdn", side_effect=AssertionError("unexpected DNS lookup")
            ),
            Server(0, None) as server,
        ):
            self.assertEqual(server.server_name, "127.0.0.1")
            self.assertGreater(server.server_port, 0)
            self.assertEqual(server.host, f"127.0.0.1:{server.server_port}")


class ServiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.port = available_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        self.marker = self.data / "service.json"
        launch(self.data, "start", "--port", self.port)
        self.addCleanup(launch, self.data, "stop")
        self.headers = {"Origin": self.origin, "Content-Type": "application/json"}

    def fetch(self, path, data=None, expected=200, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(
                "GET" if data is None else "POST",
                path,
                None if data is None else json.dumps(data),
                self.headers | headers,
            )
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            return json.load(response)
        finally:
            conn.close()

    def unlock(self):
        code = json.loads(self.marker.read_text())["code"]
        token = self.fetch("/api/unlock", {"code": code})["token"]
        self.headers["Authorization"] = "Bearer " + token

    def test_owner_only(self):
        self.fetch("/api/state", expected=401)
        self.fetch("/api/unlock", {"code": "bad"}, expected=401)
        self.fetch("/api/state", {}, expected=401)
        self.unlock()
        self.fetch("/api/state", {}, expected=403, Origin="https://elsewhere.test")
        self.fetch("/api/state", expected=403, Host="elsewhere.test")
        self.fetch("/api/stop", {}, expected=404)
        self.fetch("/api/state", {"revision": 1}, expected=409)
        self.fetch("/api/state", {"revision": 0, "agents": [{}]}, expected=400)
        self.assertEqual(self.fetch("/api/state")["agents"], [])
        self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.data / "web.log").read_text(), "")

    def test_two_agents_restart_and_stale_tab(self):
        self.unlock()
        a = example()
        b = dict(a, name="Second", id="second")
        self.fetch("/api/draft", {"revision": 0, "step": 3, "draft": a})
        self.assertEqual(self.fetch("/api/draft")["draft"], a)
        self.fetch("/api/state", {"revision": 0, "agents": [a, b]})
        self.fetch("/api/state", {"revision": 0, "agents": []}, expected=409)
        self.assertEqual(self.fetch("/api/draft"), {})
        first = self.marker.read_text()
        launch(self.data)
        self.assertEqual(first, self.marker.read_text())
        launch(self.data, "restart")
        self.fetch("/api/state", expected=401)
        self.unlock()
        self.assertEqual(self.fetch("/api/state")["agents"], [a, b])
        for item in (a, b):
            path = self.data / "workspace/agents" / (item["id"] + ".md")
            self.assertIn(item["name"], path.read_text())

    def test_busy_port_and_stale_marker(self):
        with tempfile.TemporaryDirectory() as other:
            result = launch(other, "start", "--port", self.port, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--port", result.stderr)
        stale = self.marker.read_text()
        launch(self.data, "stop")
        self.marker.write_text(stale)
        launch(self.data, "start", "--port", self.port)
        self.assertNotEqual(self.marker.read_text(), stale)
