"""Small single-user web app. By default no model, plugin or runtime is contacted."""

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HERE = Path(__file__).resolve().parent
LIMIT = 4 * 1024 * 1024
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")


def page(hosted=True):
    def read(name):
        return (HERE / name).read_text(encoding="utf-8")

    return (
        read("index.html")
        .replace("/*STYLE*/", read("style.css"))
        .replace(
            "/*APP*/",
            read("scene.js")
            + "\nconst hosted = "
            + json.dumps(hosted)
            + ";\n"
            + read("app.js"),
        )
    ).encode()


def agent_file(agent):
    lines = ["---", "name: " + json.dumps(agent["name"], ensure_ascii=False)]
    if agent["model"]:
        lines += ["model: " + agent["model"]]
    if not agent["enabled"]:
        lines += ["enabled: false"]
    if agent["calendar"]:
        lines += ["plugins:", "  calendar: [read]"]
    if agent["schedule"] != "off":
        hour, minute = map(int, agent["time"].split(":"))
        days = {"weekdays": "1-5", "daily": "*", "weekly": "1"}[agent["schedule"]]
        lines += [
            "schedules:",
            f'  - cron: "{minute} {hour} * * {days}"',
            "    timezone: " + json.dumps(agent["timezone"]),
        ]
    return "\n".join([*lines, "---", agent["instructions"].strip(), ""])


def validate(agents):
    if not isinstance(agents, list) or len(agents) > 60:
        raise ValueError("A workspace can hold up to 60 agents.")
    ids = set()
    for a in agents:
        if not isinstance(a, dict) or not SLUG.fullmatch(a["id"]) or a["id"] in ids:
            raise ValueError("Every agent needs a different, valid filename.")
        ids.add(a["id"])
        for key, size in (("name", 64), ("instructions", 8000), ("notes", 8000)):
            if not isinstance(a[key], str) or len(a[key]) > size or "\0" in a[key]:
                raise ValueError("Invalid text in " + key)
        if not a["instructions"].strip() or not a["name"].strip() or "\n" in a["name"]:
            raise ValueError("Enter both a name and instructions.")
        if not isinstance(a["model"], str) or (
            a["model"] and not SLUG.fullmatch(a["model"])
        ):
            raise ValueError("Invalid model profile.")
        if a["schedule"] not in ("off", "daily", "weekdays", "weekly"):
            raise ValueError("Unknown schedule.")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", a["time"]):
            raise ValueError("Choose a valid time.")
        if not re.fullmatch(r"[a-zA-Z0-9_+/-]{1,80}", a["timezone"]):
            raise ValueError("Invalid time zone.")
        ZoneInfo(a["timezone"])
        if any(type(a[k]) is not bool for k in ("calendar", "telegram", "enabled")):
            raise ValueError("Invalid access settings.")
        if (
            type(a["kind"]) is not int
            or a["kind"] not in (0, 1, 2, 3)
            or not isinstance(a["messages"], list)
        ):
            raise ValueError("Invalid agent.")
        for turn in a["messages"]:
            if not isinstance(turn["q"], str) or not isinstance(turn["a"], str):
                raise TypeError("Invalid message.")


def write_atomic(path, text):
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


class Workspace:
    def __init__(self, path, live):
        self.home = path
        self.project = path / "workspace"
        self.defs = self.project / "agents"
        self.defs.mkdir(parents=True, exist_ok=True)
        self.file = path / "state.json"
        self.lock = threading.RLock()
        self.cli = shutil.which("ansi") if live else None
        if live and not self.cli:
            raise SystemExit("Install and configure ansi before using --live.")
        self.state = {"revision": 0, "agents": []}
        if self.file.exists():
            self.state = json.loads(self.file.read_text(encoding="utf-8"))
            validate(self.state["agents"])
        self.busy = False

    def snapshot(self):
        return {**self.state, "live": bool(self.cli), "busy": self.busy}

    def commit(self, agents):
        validate(agents)
        state = {"revision": self.state["revision"] + 1, "agents": agents}
        text = json.dumps(state, ensure_ascii=False, indent=2)
        if len(text.encode()) > LIMIT:
            raise ValueError(
                "Workspace limit reached. Clear an old conversation first."
            )
        previous = {a["id"]: a for a in self.state["agents"]}
        current = {a["id"]: a for a in agents}
        changed = current.keys() != previous.keys() or any(
            agent_file(previous[key]) != agent_file(current[key])
            for key in current.keys() & previous.keys()
        )
        for slug in current.keys() - previous.keys():
            if (self.defs / (slug + ".md")).exists():
                raise ValueError(
                    "This agent file already exists. Choose a different name."
                )
        for slug, a in current.items():
            dest = self.defs / (slug + ".md")
            if (
                slug not in previous
                or agent_file(a) != agent_file(previous[slug])
                or not dest.exists()
            ):
                write_atomic(dest, agent_file(a))
        for slug in previous.keys() - current.keys():
            (self.defs / (slug + ".md")).unlink(missing_ok=True)
        write_atomic(self.file, text)
        self.state = state
        result = self.snapshot()
        if self.cli and changed:
            try:
                reload = subprocess.run(
                    [self.cli, "-C", str(self.project), "runtime", "reload"],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=30,
                )
                if reload.returncode:
                    result["warning"] = (
                        "Saved locally. Run ansi runtime reload in the assistant workspace before relying on schedules."
                    )
            except (OSError, subprocess.TimeoutExpired):
                result["warning"] = (
                    "Saved locally. Could not reload the runtime. Check it before relying on schedules."
                )
        return result

    def chat(self, data):
        # Live mode is opt-in on loopback. Keep the executable, agent identity
        # and workspace under server control. Pass the prompt via stdin.
        with self.lock:
            if self.busy or data["revision"] != self.state["revision"]:
                raise ValueError("The workspace changed or is busy. Please reload.")
            a = next((x for x in self.state["agents"] if x["id"] == data["id"]), None)
            if not self.cli or not a or not a["enabled"]:
                raise ValueError("This agent is unavailable.")
            text = data["prompt"].strip()
            if not text or len(text) > 4000:
                raise ValueError("Enter a message up to 4,000 characters.")
            self.busy = True
        try:
            session = a.get("session")
            if session and not re.fullmatch(r"assistant-[a-f0-9]{24}", session):
                raise ValueError("Invalid conversation.")
            name = session or "assistant-" + secrets.token_hex(12)
            base = [self.cli, "-C", str(self.project)]
            args = ["--agent", a["id"], "--resume" if session else "--name", name]
            result = subprocess.run(
                base + args + ["-"],
                input=text,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            if result.returncode:
                raise ValueError(
                    "ansi could not finish this turn. Check the runtime, model and plugin settings with ansi doctor."
                )
            with self.lock:
                update = {
                    **a,
                    "session": name,
                    "messages": [
                        *a["messages"],
                        {"q": text, "a": result.stdout.strip()},
                    ],
                }
                return self.commit(
                    [update if item is a else item for item in self.state["agents"]]
                )
        finally:
            with self.lock:
                self.busy = False


class Handler(BaseHTTPRequestHandler):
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
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        return self.headers.get("Host", "") in self.server.hosts

    def do_GET(self):
        if not self.valid_host():
            return self.respond({"error": "Invalid host."}, 403)
        path = urlsplit(self.path).path
        if path == "/":
            return self.respond(page())
        if path == "/api/state":
            with self.server.app.lock:
                return self.respond(self.server.app.snapshot())
        self.respond({"error": "Not found."}, 404)

    def do_POST(self):
        if (
            self.path == "/api/stop"
            and self.client_address[0] == "127.0.0.1"
            and secrets.compare_digest(
                self.headers.get("X-Stop-Key", ""), self.server.stop_key
            )
        ):
            self.respond({"status": "Stopping the web service."})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        origin = self.headers.get("Origin")
        if (
            not self.valid_host()
            or self.headers.get("X-Ansi-Assistant") != "1"
            or self.headers.get_content_type() != "application/json"
            or (origin and origin not in self.server.origins)
        ):
            return self.respond({"error": "Please use the assistant web app."}, 403)
        env = self.server.app
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= LIMIT:
                raise ValueError("Invalid request size.")
            data = json.loads(self.rfile.read(length))
            with env.lock:
                if env.busy or data["revision"] != env.state["revision"]:
                    return self.respond(
                        {
                            "error": "The workspace changed or is busy. Reload to see the latest version."
                        },
                        409,
                    )
                if self.path == "/api/state":
                    if env.cli:
                        validate(data["agents"])
                        # Only the server can supply a live session reference.
                        previous = {a["id"]: a for a in env.state["agents"]}
                        for agent in data["agents"]:
                            agent.pop("session", None)
                            old = previous.get(agent["id"])
                            if (
                                old
                                and old.get("session")
                                and agent["messages"]
                                and agent_file(old) == agent_file(agent)
                            ):
                                agent["session"] = old["session"]
                    return self.respond(env.commit(data["agents"]))
                if self.path != "/api/chat" or not env.cli:
                    return self.respond({"error": "Not found."}, 404)
            result = env.chat(data)
            self.respond({**result, "busy": False})
        except (KeyError, TypeError, ZoneInfoNotFoundError, AttributeError):
            self.respond({"error": "Invalid workspace data."}, 400)
        except ValueError as exc:
            self.respond({"error": str(exc)}, 400)
        except subprocess.TimeoutExpired:
            self.respond(
                {"error": "The turn timed out. Check ansi ls before resubmitting."}, 504
            )
        except OSError:
            self.respond({"error": "Could not read the workspace or start ansi."}, 500)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=["start", "serve", "status", "stop", "export"],
        nargs="?",
        default="start",
    )
    parser.add_argument("--data", type=Path, help="Dedicated folder for this workspace")
    parser.add_argument("--port", type=int, default=3784)
    parser.add_argument(
        "--live", action="store_true", help="Enable real local ansi turns on loopback"
    )
    parser.add_argument("--preview-host", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command == "export":
        sys.stdout.buffer.write(page(False))
        return
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port between 1 and 65535.")
    if args.preview_host and (
        args.live
        or not re.fullmatch(r"[a-z0-9]+--[0-9]+--preview\.chatgpt\.site", args.preview_host)
    ):
        parser.error("Cloud previews are limited to demo mode.")
    os.umask(0o077)
    data = (
        args.data
        or Path.home()
        / ".local/share/ansi-assistant"
        / ("live" if args.live else "demo")
    ).resolve()
    data.mkdir(parents=True, exist_ok=True)
    addr = f"127.0.0.1:{args.port}"
    url = f"http://{addr}/"
    marker = data / "service.json"

    def running():
        try:
            meta = json.loads(marker.read_text())
            if meta["port"] != args.port or meta.get("live") != args.live:
                return False
            os.kill(meta["pid"], 0)
            with urlopen(url + "api/state", timeout=1) as res:
                return json.load(res).get("live") == args.live
        except (OSError, KeyError, ValueError):
            return False

    if args.command in ("status", "stop"):
        if not running():
            print("No matching web service running.")
            return
        if args.command == "stop":
            # Signal only the local server with the matching private shutdown key.
            from urllib.request import Request

            token = json.loads(marker.read_text())["key"]
            req = Request(url + "api/stop", data=b"", headers={"X-Stop-Key": token})
            with urlopen(req, timeout=3) as res:
                print(json.load(res)["status"])
        else:
            print("Running at", url)
        return
    if args.command in ("serve", "start") and marker.is_file():
        try:
            meta = json.loads(marker.read_text())
            os.kill(meta["pid"], 0)
            if (
                args.command == "serve"
                or meta.get("port") != args.port
                or meta.get("live") != args.live
            ):
                raise SystemExit("A service is already using this data directory.")
        except (ProcessLookupError, KeyError, ValueError):
            pass
    if args.command == "start":
        if not running():
            log = data / "web.log"
            with log.open("ab") as output:
                child = subprocess.Popen(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "serve",
                        "--data",
                        str(data),
                        "--port",
                        str(args.port),
                    ]
                    + (["--live"] if args.live else [])
                    + (
                        ["--preview-host", args.preview_host]
                        if args.preview_host
                        else []
                    ),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    start_new_session=True,
                )
            for _ in range(60):
                if child.poll() is not None:
                    raise SystemExit(f"Could not start the web app. Check {log}")
                if running():
                    break
                time.sleep(0.1)
            else:
                raise SystemExit(f"Timed out starting the web app. Check {log}")
        print("ansi Assistant is running at", url)
        return
    bind = "0.0.0.0" if args.preview_host else "127.0.0.1"
    with ThreadingHTTPServer((bind, args.port), Handler) as server:
        server.hosts = {addr, f"localhost:{args.port}"}
        server.origins = {"http://" + host for host in server.hosts}
        if args.preview_host:
            server.hosts.add(args.preview_host)
            server.hosts.add(args.preview_host + ":" + str(args.port))
            server.origins.add("https://" + args.preview_host)
        server.app = Workspace(data, args.live)
        server.stop_key = secrets.token_hex(32)
        write_atomic(
            marker,
            json.dumps(
                {
                    "pid": os.getpid(),
                    "port": args.port,
                    "key": server.stop_key,
                    "live": args.live,
                }
            ),
        )
        print(f"Serving {url} with data in {data}", flush=True)
        try:
            server.serve_forever(poll_interval=0.15)
        except KeyboardInterrupt:
            pass
        finally:
            marker.unlink(missing_ok=True)


if __name__ == "__main__":
    run()
