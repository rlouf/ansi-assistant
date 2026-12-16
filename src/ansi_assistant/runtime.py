"""Small boundary around the release CLI. Never expose raw diagnostics to the browser."""

import json
import os
import re
import subprocess
import time

from .install import boot_path
from .markdown import parse_agent

PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
SESSION = re.compile(r"assistant-[a-f0-9]{24}")


class Runtime:
    def __init__(self, cli, home):
        self.cli = cli
        self.project = home / "workspace"
        self.env = dict(os.environ, ANSI_SESSION_STORE=str(home / "sessions.sqlite"))
        boot = boot_path()
        if boot.is_dir():
            self.env.update(
                MINIMAL_VM_KERNEL=str(boot / "vmlinuz"),
                MINIMAL_VM_INITRD=str(boot / "initramfs.cpio.gz"),
            )
        self.child = None

    def command(self, *args, project=None):
        return [self.cli, "-C", str(project or self.project), *args]

    def run(self, *args, project=None, prompt=None, timeout=15):
        try:
            return subprocess.run(
                self.command(*args, project=project),
                env=self.env,
                check=False,
                input=prompt,
                stdin=subprocess.DEVNULL if prompt is None else None,
                capture_output=True,
                encoding="utf-8",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(
                "ansi timed out. Check the runtime before retrying."
            ) from exc

    def inspect(self, *args, project=None):
        result = self.run(*args, "--json", project=project)
        if result.returncode:
            raise ValueError(
                "ansi could not load this configuration. Check your agents and model profiles."
            )
        return json.loads(result.stdout)

    def profiles(self):
        # The CLI also reports endpoint URLs, credential details and local paths.
        return [
            {
                "name": p["name"],
                "default": p["default"],
                "ready": p["auth"]["ready"],
            }
            for p in self.inspect("models")
            if PROFILE.fullmatch(p["name"])
        ]

    def check_model(self, name):
        if not any(p["name"] == name and p["ready"] for p in self.profiles()):
            raise ValueError(
                "Profile unavailable. Run ansi-assistant login, refresh profiles and try again."
            )
        result = self.run("models", "doctor", name, "--json", timeout=60)
        if result.returncode or not json.loads(result.stdout)["ok"]:
            raise ValueError(
                f"Could not verify {name}. Check sign-in or start the local model, then retry."
            )

    def validate(self, stage, enabled):
        loaded = self.inspect("agents", project=stage)["agents"]
        if {a["slug"] for a in loaded} != enabled:
            raise ValueError("The enabled agents don’t match the files ansi loaded.")

    def status(self, *, starting=False):
        # status exits 1 for a stopped runtime.
        report = json.loads(self.run("runtime", "status", "--json").stdout)
        # A newly spawned daemon holds its lease before publishing metadata
        # and accepting control requests. Only tolerate this during startup.
        if (
            starting
            and report["status"] == "degraded"
            and report.get("project_root") in (None, str(self.project))
        ):
            return False
        if report["status"] in ("stopped", "stale"):
            return False
        if report["status"] != "running" or report["project_root"] != str(self.project):
            raise ValueError(
                "Check the runtime serving this workspace before continuing."
            )
        if not report["runtime"]["serving_background"]:
            raise ValueError(
                "This database is in interactive mode. Stop its runtime and try again."
            )
        return True

    def stop(self):
        if self.status() and self.run("runtime", "stop", timeout=30).returncode:
            raise ValueError("Could not stop the Assistant runtime. Check its status.")
        if self.child:
            self.child.poll()

    def check_credentials(self):
        required = set()
        for path in (self.project / "agents").glob("*.md"):
            agent = parse_agent(path.stem, path.read_text(encoding="utf-8"))
            if agent["enabled"]:
                required.add(agent["model"])
        ready = {p["name"] for p in self.profiles() if p["ready"]}
        if required - ready:
            raise ValueError(
                "Enabled agents need available model credentials. Run ansi-assistant login and retry."
            )
        return ready

    def activate(self, enabled):
        if not enabled:
            # ansi rejects a reload with zero enabled agents.
            self.stop()
            return
        self.check_credentials()
        if self.status():
            if self.run("runtime", "reload", timeout=30).returncode:
                raise ValueError(
                    "ansi could not reload these definitions. Check the runtime and try again."
                )
            return
        self.child = subprocess.Popen(
            self.command("runtime", "serve"),
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        # First VM setup can download and build the guest. Keep the process
        # detached from the invoking terminal, but don't report success early.
        try:
            started = time.monotonic()
            deadline = started + 600
            while self.child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.2)
                if self.status(starting=time.monotonic() - started < 15):
                    return
            raise ValueError("Runtime startup failed. Run ansi doctor.")
        except BaseException:
            if self.child.poll() is None:
                self.child.terminate()
                self.child.wait(timeout=10)
            raise

    def turn(self, slug, session, resume, prompt):
        if not SESSION.fullmatch(session):
            raise ValueError("Invalid conversation.")
        result = self.run(
            "--agent",
            slug,
            "--resume" if resume else "--name",
            session,
            "--max-steps",
            "12",
            "-",
            prompt=prompt,
            timeout=300,
        )
        if result.returncode or not result.stdout.strip():
            raise ValueError(
                "Turn stopped without a reply. Check your model and runtime before retrying."
            )
        return result.stdout.strip()

    def cancel(self, name):
        if not SESSION.fullmatch(name) or self.run("cancel", name).returncode:
            raise ValueError(
                "Could not cancel this turn. Check its status before trying again."
            )

    def sessions(self):
        if not (self.project.parent / "sessions.sqlite").exists():
            return []
        return self.inspect("ls")

    def read_turn(self, session_id, number):
        data = self.inspect("show", session_id, "--turn", str(number))["view"]["data"]
        reply = "\n".join(
            item["AssistantText"] for item in data["output"] if "AssistantText" in item
        )
        return {"q": data["input"].strip(), "a": reply.strip()}

    def runs(self, slug):
        """Join scheduled occurrences to their own sessions, never to the chat."""
        kind = f"agent.{slug}.scheduled"
        result = self.run("events", "tail", "--type", kind, "--limit", "5", "--json")
        if result.returncode:
            raise ValueError("Could not read the schedule history.")
        sessions = {s["id"]: s for s in self.sessions() if s["agent"] == slug}
        runs = []
        for line in reversed(result.stdout.splitlines()):
            event = json.loads(line)
            if event["type"] != kind or event["source"] != "ansi:scheduler":
                continue
            session = sessions.get(f"agent/{slug}/{event['id']}")
            status = session["status"] if session else "pending"
            answer = ""
            if status == "completed" and session["turns"]:
                answer = self.read_turn(session["id"], session["turns"])["a"]
            runs.append(
                {
                    "time": event["payload"]["timestamp"],
                    "status": status,
                    "reply": answer,
                }
            )
        return runs
