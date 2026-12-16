"""Opt-in per-project systemd user unit. Never write provider keys to a unit."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .workspace import write_atomic

HEADER = "# Managed by ansi-assistant\n"


def unit_path(data):
    key = hashlib.sha256(os.fsencode(data)).hexdigest()[:16]
    return (
        Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        / "systemd/user"
        / f"ansi-assistant-{key}.service"
    )


def quote(value):
    text = str(value)
    if not text.isprintable():
        raise ValueError("Use printable service paths.")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def command(project, data, port):
    return [
        sys.executable,
        "-m",
        "ansi_assistant",
        "serve",
        "--background",
        "--live",
        "--project",
        str(project),
        "--data",
        str(data),
        "--port",
        str(port),
    ]


def environment():
    paths = [p for p in os.environ["PATH"].split(os.pathsep) if os.path.isabs(p)]
    values = {"PATH": os.pathsep.join(paths)}
    if os.getenv("CODEX_HOME"):
        values["CODEX_HOME"] = str(Path(os.environ["CODEX_HOME"]).resolve())
    return [f"{k}={v}" for k, v in values.items()]


def render(project, data, port):
    workdir = str(Path(__file__).resolve().parents[1])
    if not workdir.isprintable():
        raise ValueError("Install Assistant under a printable path.")
    start = " ".join(
        quote(arg).replace("$", "$$") for arg in command(project, data, port)
    )
    env = " ".join(map(quote, environment()))
    return (
        HEADER
        + f"""[Unit]
Description=ansi Assistant
After=network-online.target

[Service]
Type=simple
UMask=0077
WorkingDirectory={workdir.replace("%", "%%")}
Environment={env}
ExecStart={start}
Restart=on-failure
RestartSec=10
TimeoutStopSec=60
KillMode=mixed

[Install]
WantedBy=default.target
"""
    )


def ctl(*args):
    subprocess.run(["systemctl", "--user", *args], check=True, timeout=90)


def managed(path):
    if path.is_symlink() or (path.exists() and not path.read_text().startswith(HEADER)):
        raise ValueError(f"Refusing to overwrite an unrelated service at {path}.")
    return path.exists()


def enable(project, data, port):
    if sys.platform != "linux" or not all(
        shutil.which(x) for x in ("systemd-run", "systemctl", "loginctl")
    ):
        raise ValueError("Always-on mode requires Linux and a systemd user session.")
    path = unit_path(data)
    managed(path)
    # The login shell and the long-running service manager can have different groups.
    check = [
        "systemd-run",
        "--user",
        "--pipe",
        "--wait",
        "--collect",
        "--quiet",
        "--working-directory=" + str(Path(__file__).resolve().parents[1]),
        *["--setenv=" + v for v in environment()],
        sys.executable,
        "-m",
        "ansi_assistant",
        "doctor",
        "--project",
        str(project),
        "--data",
        str(data),
        "--service-check",
    ]
    if subprocess.run(check, check=False, timeout=90).returncode:
        raise ValueError(
            "Service preflight failed. Check KVM group membership and model credentials in the user service, then retry."
        )
    if (
        subprocess.check_output(
            ["loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value"],
            text=True,
        ).strip()
        != "yes"
    ):
        raise ValueError(
            "Run loginctl enable-linger for your account to keep services running after logout, then retry."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, render(project, data, port))
    ctl("daemon-reload")
    ctl("enable", "--now", path.name)
    print(f"Enabled {path.name}. Use ansi-assistant disable-service to remove it.")


def disable(data):
    path = unit_path(data)
    if managed(path):
        ctl("disable", "--now", path.name)
        path.unlink()
        ctl("daemon-reload")
