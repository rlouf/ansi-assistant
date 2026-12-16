"""Start the local ansi Assistant web app. By default, use an offline demo."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from .install import check_host, find_cli, root
from .page import page
from .server import Server
from .workspace import Workspace, write_atomic


def address(meta):
    return f"http://127.0.0.1:{int(meta['port'])}/"


def connect(meta, stop=False):
    # Connect directly to the numeric loopback address. Local control never
    # needs proxy discovery, redirects or an HTTPS trust store.
    conn = http.client.HTTPConnection("127.0.0.1", int(meta["port"]), timeout=1)
    try:
        if stop:
            conn.request("POST", "/api/stop", headers={"X-Stop-Key": meta["key"]})
        else:
            conn.request("GET", "/health")
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("Unexpected response from the Assistant port.")
        return json.load(response)
    finally:
        conn.close()


def running(marker, mode):
    try:
        meta = json.loads(marker.read_text())
        if meta["mode"] == mode and connect(meta)["instance"] == meta["instance"]:
            return meta
    except (OSError, KeyError, ValueError, http.client.HTTPException):
        pass
    return None


def announce(meta, open_browser):
    print(f"ansi Assistant ({meta['mode']}) is running at {address(meta)}")
    print("Browser unlock code:", meta["code"], flush=True)
    if open_browser:
        webbrowser.open(address(meta))


def serve(marker, port, mode, cli, background, project):
    with (marker.parent / "service.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(
                "A service is already using this data directory."
            ) from None
        app = Workspace(marker.parent, cli, chat_only=mode == "chat", project=project)
        with Server(port, app) as server:
            app.reopen()
            meta = {
                "pid": os.getpid(),
                "port": server.server_port,
                "mode": mode,
                "instance": server.instance,
                "code": server.code,
                "key": server.stop_key,
            }
            write_atomic(marker, json.dumps(meta))
            if not background:
                announce(meta, False)
            try:
                server.serve_forever(poll_interval=0.1)
            except KeyboardInterrupt:
                pass
            finally:
                marker.unlink(missing_ok=True)
                if app.runtime:
                    with app.lock:
                        app.runtime.stop()


def start(marker, port, mode, project):
    log = marker.parent / "web.log"
    command = [
        sys.executable,
        "-m",
        "ansi_assistant",
        "serve",
        "--background",
        "--project",
        str(project),
        "--data",
        str(marker.parent),
        "--port",
        str(port),
    ]
    if mode != "demo":
        command.append("--chat-only" if mode == "chat" else "--live")
    with log.open("ab") as output:
        child = subprocess.Popen(
            command,
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
    for _ in range(6000):
        meta = running(marker, mode)
        if meta:
            return meta
        if child.poll() is not None:
            raise ValueError(
                f"Could not start on port {port}. Try --port {port + 1} or check {log}."
            )
        time.sleep(0.1)
    raise ValueError(f"Startup timed out. Check {log}.")


def stop(marker, meta):
    connect(meta, stop=True)
    for _ in range(350):
        if not marker.exists():
            # The service holds this lock until its dedicated runtime has stopped.
            with (marker.parent / "service.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
            print("Assistant stopped. Its routines won’t run until you start it again.")
            return
        time.sleep(0.1)
    raise ValueError("Shutdown is still pending. Check status before restarting.")


def run(args):
    if args.command == "export":
        sys.stdout.buffer.write(page(False))
        return
    if args.command == "login":
        cli = find_cli()
        print(
            "ansi init can contact your provider and update your personal model profiles."
        )
        subprocess.run([cli, "init"], check=True)
        return
    live = args.live or args.command == "setup"
    mode = "chat" if args.chat_only else "live" if live else "demo"
    port = (
        args.port
        if args.port is not None
        else {"demo": 3784, "live": 3785, "chat": 3786}[mode]
    )
    if not 1 <= port <= 65535:
        raise ValueError("Choose a port between 1 and 65535.")
    project = args.project.expanduser().resolve(strict=True)
    if not project.is_dir():
        raise ValueError("--project must be a directory.")
    data = (args.data or root() / mode).expanduser().resolve()
    # Keep the original private directory for the first project in each mode.
    if not args.data and (data / "state.json").exists():
        bound = json.loads((data / "state.json").read_text()).get("sourceRoot")
        if bound and bound != str(project / ".ansi" / "agents"):
            key = hashlib.sha256(os.fsencode(project)).hexdigest()[:20]
            data = root() / "projects" / key / mode
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    if data.stat().st_uid != os.getuid() or data.stat().st_mode & 0o077:
        raise ValueError(
            "Choose a private --data directory owned by you with permissions 0700."
        )
    marker = data / "service.json"
    meta = running(marker, mode)
    if args.command in ("status", "stop"):
        if not meta:
            print(f"No {mode} service running.")
        elif args.command == "status":
            announce(meta, False)
        else:
            stop(marker, meta)
        return
    if meta and args.command == "restart":
        port = args.port or meta["port"]
        stop(marker, meta)
        meta = None
    if not meta:
        if mode == "live":
            check_host()
        cli = find_cli(install=args.command == "setup") if mode != "demo" else None
        if args.command == "serve":
            serve(marker, port, mode, cli, args.background, project)
            return
        meta = start(marker, port, mode, project)
    announce(meta, not args.no_open)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        choices=[
            "start",
            "setup",
            "login",
            "serve",
            "status",
            "stop",
            "restart",
            "export",
        ],
    )
    parser.add_argument(
        "--data", type=Path, help="Dedicated private directory for this workspace"
    )
    parser.add_argument(
        "--port", type=int, help="Loopback port (demo 3784, live 3785, chat 3786)"
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Print the address without opening the browser",
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=Path.cwd(),
        help="Directory containing .ansi/agents (default: current directory)",
    )
    parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--live", action="store_true", help="Use ansi and its VM (default for setup)"
    )
    modes.add_argument(
        "--chat-only",
        action="store_true",
        help="Use real models with the shell disabled",
    )
    try:
        run(parser.parse_args())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Setup interrupted. Rerun the same command to continue.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
