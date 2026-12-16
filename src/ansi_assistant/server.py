"""Private loopback HTTP interface. Only the CLI can stop the service."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

from .page import page
from .workspace import LIMIT, Conflict, write_atomic


class LoopbackServer(ThreadingHTTPServer):
    def __init__(self, port, handler):
        super().__init__(("127.0.0.1", port), handler)

    def server_bind(self):
        # HTTPServer normally calls getfqdn() after binding. Reverse DNS can
        # stall on macOS, and our only valid host is the numeric address.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Server(LoopbackServer):
    def __init__(self, port, app):
        super().__init__(port, Handler)
        self.app = app
        self.host = f"127.0.0.1:{self.server_port}"
        self.instance = secrets.token_hex(16)
        self.stop_key = secrets.token_hex(32)
        self.code = secrets.token_hex(8)
        self.token = secrets.token_hex(32)

    def serve_forever(self, poll_interval=0.5):
        # Keep health checks and shutdown responsive during runtime reloads.
        stopped = threading.Event()
        watcher = threading.Thread(target=self.watch, args=(stopped,), daemon=True)
        watcher.start()
        try:
            super().serve_forever(poll_interval)
        finally:
            stopped.set()
            watcher.join()

    def watch(self, stopped):
        while not stopped.wait(2):
            with self.app.lock:
                if stopped.is_set():
                    return
                if self.app.state.get("pending"):
                    # Reconcile a completed turn even if the browser closed.
                    try:
                        self.app.refresh()
                    except (OSError, ValueError, KeyError) as exc:
                        self.app.sync_error = (
                            f"Cannot read the pending conversation: {exc}"
                        )
                self.app.sync()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Even rejected URLs can contain private text.
        pass

    def respond(self, obj, status=200):
        html = isinstance(obj, bytes)
        body = obj if html else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header(
            "Content-Type",
            ("text/html" if html else "application/json") + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def allowed(self):
        origin = "http://" + self.server.host
        return (
            self.headers.get_all("Host") == [self.server.host]
            and self.headers.get_all("Origin", [origin]) == [origin]
            and self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")
        )

    def authenticated(self):
        return secrets.compare_digest(
            self.headers.get("Authorization", "").encode(),
            ("Bearer " + self.server.token).encode(),
        )

    def do_GET(self):
        if not self.allowed():
            return self.respond({"error": "Invalid host or origin."}, 403)
        if self.path == "/":
            return self.respond(page())
        if self.path == "/health":
            return self.respond({"instance": self.server.instance})
        if not self.authenticated():
            return self.respond(
                {"error": "Unlock this workspace from your terminal."}, 401
            )
        self.dispatch(None)

    def do_POST(self):
        if not self.allowed():
            return self.respond({"error": "Invalid host or origin."}, 403)
        if self.path == "/api/stop" and secrets.compare_digest(
            self.headers.get("X-Stop-Key", "").encode(), self.server.stop_key.encode()
        ):
            self.respond({"status": "Stopping Assistant."})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if (
            self.headers.get("Origin") != "http://" + self.server.host
            or self.headers.get_content_type() != "application/json"
            or self.headers.get("Transfer-Encoding")
        ):
            return self.respond({"error": "Use the local Assistant web app."}, 403)
        if self.path != "/api/unlock" and not self.authenticated():
            return self.respond(
                {"error": "Unlock this workspace from your terminal."}, 401
            )
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= LIMIT:
                raise ValueError
            self.connection.settimeout(10)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise TypeError
        except (TypeError, ValueError, OSError):
            return self.respond({"error": "Invalid request."}, 400)
        if self.path == "/api/unlock":
            if not secrets.compare_digest(
                str(data.get("code", "")).encode(), self.server.code.encode()
            ):
                return self.respond({"error": "Check the code in your terminal."}, 401)
            return self.respond({"token": self.server.token})
        self.dispatch(data)

    def dispatch(self, data):
        app = self.server.app
        try:
            with app.lock:
                if data is None and self.path == "/api/state":
                    result = app.refresh()
                elif data is None and self.path == "/api/changes":
                    result = {
                        "revision": app.state["revision"],
                        "syncError": app.journal_error or app.sync_error,
                    }
                elif self.path == "/api/draft":
                    path = app.home / "draft.json"
                    if data is None:
                        draft = json.loads(path.read_text()) if path.exists() else {}
                        result = (
                            draft
                            if draft.get("revision") == app.state["revision"]
                            else {}
                        )
                    else:
                        app.check_revision(data)
                        if data.get("step"):
                            write_atomic(path, json.dumps(data))
                        else:
                            path.unlink(missing_ok=True)
                        result = {}
                elif data is None and self.path == "/api/profiles":
                    result = app.runtime.profiles() if app.runtime else []
                elif (
                    data is None and self.path.startswith("/api/runs/") and app.runtime
                ):
                    slug = self.path.removeprefix("/api/runs/")
                    if not any(a["id"] == slug for a in app.state["agents"]):
                        raise ValueError("Unknown agent.")
                    app.journal()
                    result = app.runtime.runs(slug)
                elif data is not None and self.path == "/api/state":
                    app.check_revision(data)
                    result = app.commit(
                        data["agents"], approved=data.get("approved") is True
                    )
                    (app.home / "draft.json").unlink(missing_ok=True)
                elif data is not None and self.path == "/api/chat":
                    result = app.chat(data)
                elif data is not None and self.path in ("/api/cancel", "/api/dismiss"):
                    if data["revision"] != app.state["revision"]:
                        raise Conflict(
                            "The active turn changed. Reload before cancelling."
                        )
                    result = (
                        app.cancel() if self.path == "/api/cancel" else app.dismiss()
                    )
                else:
                    return self.respond({"error": "Not found."}, 404)
            self.respond(result)
        except Conflict as exc:
            self.respond({"error": str(exc)}, 409)
        except (
            KeyError,
            TypeError,
            AttributeError,
            UnicodeError,
            json.JSONDecodeError,
        ):
            self.respond({"error": "Invalid workspace data."}, 400)
        except ValueError as exc:
            self.respond({"error": str(exc)}, 400)
        except OSError:
            self.respond({"error": "Could not read the workspace or start ansi."}, 500)
