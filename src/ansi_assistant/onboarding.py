"""Keep provider login and credentials in the terminal."""

import getpass
import json
import os
import re
import subprocess
import warnings
from pathlib import Path
from urllib.parse import urlsplit

from .runtime import PROFILE


def codex_available():
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
            return False
        token = json.loads(path.read_bytes()).get("tokens", {}).get("access_token")
        return isinstance(token, str) and bool(token.strip())
    except (ValueError, AttributeError, OSError):
        return False


def endpoint(value):
    parsed = urlsplit(value)
    local = parsed.scheme == "http" and parsed.hostname in (
        "localhost",
        "::1",
        "127.0.0.1",
    )
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.port == 0
        or re.search(r"[?#\\\s]", value)
        or not value.isprintable()
        or not (local or parsed.scheme == "https")
    ):
        raise ValueError(
            "Use HTTPS or loopback HTTP without credentials, query or fragment."
        )
    base = value.rstrip("/")
    if not parsed.path.strip("/"):
        base += "/v1"
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def login(cli):
    if codex_available():
        print("Found a ChatGPT login. Choose codex to use your subscription.")
    else:
        print("For a Codex subscription, run codex login on this host first.")
    while True:
        choice = (
            input("Provider [enter for ansi init, codex, compatible, quit]: ")
            .strip()
            .lower()
        )
        if choice == "quit":
            return
        try:
            if not choice:
                subprocess.run([cli, "init"], check=True)
                return
            if choice not in ("codex", "compatible"):
                raise ValueError("Choose codex or compatible, or press enter.")
            if choice == "codex" and not codex_available():
                raise ValueError(
                    "No file-backed ChatGPT login found. Check CODEX_HOME or run codex login."
                )
            name = input("New profile name: ").strip()
            if not PROFILE.fullmatch(name):
                raise ValueError(
                    "Choose a profile name with letters, digits, dot, underscore or hyphen."
                )
            model = input("Model ID: ").strip()
            if not model:
                raise ValueError("Enter the model ID your provider supports.")
            cmd = [cli, "init", f"--name={name}", f"--model={model}"]
            if (Path.home() / ".ansi/models.toml").exists():
                cmd.append("--no-default")
            secret = None
            if choice == "compatible":
                url = endpoint(
                    input("Endpoint base URL (e.g. https://example.com/v1): ").strip()
                )
                cmd.extend(["--provider=openai-compatible", f"--url={url}"])
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    try:
                        key = getpass.getpass(
                            "API key (saved by ansi in private models.toml, blank for local): "
                        )
                    except getpass.GetPassWarning:
                        raise ValueError(
                            "Use a private terminal that supports hidden input."
                        ) from None
                if not key and urlsplit(url).hostname not in (
                    "localhost",
                    "127.0.0.1",
                    "::1",
                ):
                    raise ValueError("Enter an API key for a remote endpoint.")
                if key:
                    cmd.append("--api-key-stdin")
                    secret = key + "\n"
            else:
                cmd.append("--provider=codex")
            subprocess.run(cmd, input=secret, text=True, check=True)
            print("Profile saved. Choose Refresh profiles in Assistant.")
            return
        except (ValueError, subprocess.CalledProcessError) as exc:
            print(
                str(exc)
                if isinstance(exc, ValueError)
                else "Profile setup failed. Check the provider and retry."
            )
