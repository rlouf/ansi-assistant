"""Start the local ansi Assistant web app. By default, use an offline demo."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from . import onboarding, service
from .install import VERSION, check_host, find_cli, prepare_boot, root
from .journal import checkpoint
from .page import page
from .runtime import Runtime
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
    if meta["mode"] == "live":
        print(
            "Web service ready. Use doctor --profile NAME to check the provider. Send a message to verify an agent reply."
        )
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
        app = Workspace(marker.parent, cli, project=project)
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
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                server.serve_forever(poll_interval=0.1)
            except KeyboardInterrupt:
                pass
            finally:
                marker.unlink(missing_ok=True)
                if app.runtime and not app.journal_error:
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
        command.append("--live")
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


def doctor(args, data, meta):
    check_host()
    cli = find_cli()
    prepare_boot()
    print(f"VM prerequisites and ansi {VERSION} available.")
    file = data / "state.json"
    state = json.loads(file.read_text()) if file.exists() else {}
    checkpoint(data / "sessions.sqlite", state.get("journal"))
    runtime = Runtime(cli, data)
    runtime.project.mkdir(mode=0o700, exist_ok=True)
    ready = runtime.check_credentials()
    print("Configured profiles with credentials:", ", ".join(sorted(ready)) or "none")
    if args.service_check and not ready:
        raise ValueError(
            "Run ansi-assistant login first. The service needs persistent credentials."
        )
    if state.get("pending"):
        print(
            "Pending message preserved. Check its status in the workspace before retrying."
        )
    print("Web service:", "running" if meta else "stopped")
    print(
        "Runtime:", "running" if meta and runtime.status() else "stopped or not started"
    )
    if args.profile:
        runtime.check_model(args.profile)
        print("Provider check passed. Send a message to test the full agent.")
    else:
        print(
            "No provider request made. Use doctor --profile NAME for a live check (may incur charges)."
        )


def wait_service(marker, mode):
    for _ in range(600):
        meta = running(marker, mode)
        if meta:
            return meta
        time.sleep(0.2)
    raise ValueError(
        "Service still starting or failed. Check systemctl --user status and rerun status --live."
    )


def run(args):
    if args.always_on and args.command != "setup":
        raise ValueError("Use setup --always-on to enable a Linux service.")
    if args.profile and args.command != "doctor":
        raise ValueError("Use doctor --profile NAME.")
    if args.command == "export":
        sys.stdout.buffer.write(page(False))
        return
    if args.command == "login":
        cli = find_cli(install=True)
        print(
            "ansi init can contact your provider and update your personal model profiles."
        )
        onboarding.login(cli)
        return
    live = args.live or args.command in ("setup", "doctor", "disable-service")
    mode = "live" if live else "demo"
    port = args.port if args.port is not None else {"demo": 3784, "live": 3785}[mode]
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
    if args.command == "doctor":
        return doctor(args, data, meta)
    if args.command == "disable-service":
        return service.disable(data)
    unit = service.unit_path(data)
    managed = live and service.managed(unit)
    if args.always_on:
        if meta:
            raise ValueError(
                "Stop the live service first with stop --live, then retry setup --always-on."
            )
        check_host()
        find_cli(install=True)
        prepare_boot()
        service.enable(project, data, port)
        return announce(wait_service(marker, mode), not args.no_open)
    if managed and args.command not in ("status", "serve"):
        if args.command == "stop":
            return service.ctl("stop", unit.name)
        service.ctl("restart" if args.command == "restart" else "start", unit.name)
        return announce(wait_service(marker, mode), not args.no_open)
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
            while True:
                try:
                    check_host()
                    break
                except ValueError as exc:
                    if args.command != "setup" or not sys.stdin.isatty():
                        raise
                    print(exc)
                    if input(
                        "Fix the prerequisite in another terminal. Retry now? [y/N] "
                    ).strip().lower() not in ("y", "yes"):
                        raise
        cli = find_cli(install=args.command == "setup") if mode != "demo" else None
        if mode == "live":
            prepare_boot()
        if (
            args.command == "setup"
            and sys.stdin.isatty()
            and not (Path.home() / ".ansi/models.toml").exists()
        ):
            if onboarding.codex_available():
                print("Found a ChatGPT login for Codex.")
            if input("Set up a model profile now? [y/N] ").strip().lower() in (
                "y",
                "yes",
            ):
                onboarding.login(cli)
        if args.command == "serve":
            serve(marker, port, mode, cli, args.background, project)
            return
        meta = start(marker, port, mode, project)
    announce(meta, not args.no_open)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="ansi-assistant 0.2.0")
    parser.add_argument(
        "--always-on",
        action="store_true",
        help="Enable a Linux user service during setup",
    )
    parser.add_argument(
        "--profile", help="Verify this profile with the provider during doctor"
    )
    parser.add_argument("--service-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        choices=[
            "start",
            "setup",
            "login",
            "doctor",
            "disable-service",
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
    parser.add_argument("--port", type=int, help="Loopback port (demo 3784, live 3785)")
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
    parser.add_argument(
        "--live", action="store_true", help="Use ansi and its VM (default for setup)"
    )
    try:
        run(parser.parse_args())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Setup interrupted. Rerun the same command to continue.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
