"""Single-writer workspace. Keep browser edits separate from live runtime state."""

import json
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path
from zoneinfo import ZoneInfo

from .runtime import PROFILE, SESSION, Runtime

LIMIT = 4 * 1024 * 1024
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
FIELDS = {
    "id",
    "kind",
    "name",
    "instructions",
    "notes",
    "model",
    "enabled",
    "schedule",
    "time",
    "timezone",
    "telegram",
    "calendar",
    "messages",
}


def agent_file(agent):
    lines = ["---", "name: " + json.dumps(agent["name"], ensure_ascii=False)]
    if agent["model"]:
        lines += ["model: " + json.dumps(agent["model"])]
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
            "    catchup: latest",
        ]
    return "\n".join([*lines, "---", agent["instructions"].strip(), ""])


def validate(agents):
    if not isinstance(agents, list) or len(agents) > 60:
        raise ValueError("A workspace can hold up to 60 agents.")
    ids = {"interactive"}
    names = set()
    for a in agents:
        if not isinstance(a, dict) or not SLUG.fullmatch(a["id"]) or a["id"] in ids:
            raise ValueError("Every agent needs a different, valid filename.")
        ids.add(a["id"])
        for key, size in (("name", 64), ("instructions", 8000), ("notes", 8000)):
            if not isinstance(a[key], str) or len(a[key]) > size or "\0" in a[key]:
                raise ValueError("Invalid text in " + key)
        if (
            not a["instructions"].strip()
            or not a["name"].strip()
            or not a["name"].isprintable()
        ):
            raise ValueError("Enter both a name and instructions.")
        name = a["name"].strip().casefold()
        if name in names:
            raise ValueError("Choose different names for your agents.")
        names.add(name)
        if not isinstance(a["model"], str) or (
            a["model"] and not PROFILE.fullmatch(a["model"])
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


def definitions(agents):
    return {a["id"]: agent_file(a) for a in agents}


class Workspace:
    def __init__(self, path, cli=None, *, chat_only=False):
        self.home = path
        self.project = path / "workspace"
        self.defs = self.project / "agents"
        self.file = path / "state.json"
        self.lock = threading.RLock()
        self.runtime = Runtime(cli, path, chat_only) if cli else None
        self.mode = ("chat" if chat_only else "live") if cli else "demo"
        self.worker = None
        self.startup_error = None
        self.defs.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.state = {
            "version": 1,
            "mode": self.mode,
            "workspaceId": secrets.token_hex(12),
            "revision": 0,
            "agents": [],
        }
        if self.file.exists():
            self.state = json.loads(self.file.read_text(encoding="utf-8"))
            if self.state.get("version") != 1 or self.state.get("mode") != self.mode:
                raise ValueError(
                    "This directory belongs to another workspace mode or version. Choose another --data path."
                )
            validate(self.state["agents"])
        else:
            write_atomic(self.file, json.dumps(self.state))

    def snapshot(self):
        return {
            **self.state,
            "live": bool(self.runtime),
            "busy": bool(self.state.get("pending")),
            "startupError": self.startup_error,
        }

    def check_revision(self, data):
        if self.state.get("pending") or data["revision"] != self.state["revision"]:
            raise Conflict(
                "The workspace changed or is busy. Reload for the latest version."
            )

    def check_files(self):
        old = definitions(self.state["agents"])
        if self.project.is_symlink() or self.defs.is_symlink():
            raise ValueError("Choose a dedicated workspace without symlinks.")
        if self.runtime and {p.name for p in self.defs.iterdir()} != {
            f"{s}.md" for s in old
        }:
            raise ValueError(
                "The live agents directory changed outside Assistant. Restore it before continuing."
            )
        for slug, contents in old.items():
            dest = self.defs / (slug + ".md")
            if (
                dest.is_symlink()
                or not dest.is_file()
                or dest.read_bytes() != contents.encode()
            ):
                raise ValueError(
                    f"{slug}.md changed outside Assistant. Restore the original file first."
                )

    def _save(self, **updates):
        state = {**self.state, **updates, "revision": self.state["revision"] + 1}
        text = json.dumps(state, ensure_ascii=False, indent=2)
        if len(text.encode()) > LIMIT:
            raise ValueError(
                "Workspace limit reached. Clear an old conversation first."
            )
        write_atomic(self.file, text)
        self.state = state

    def _write_files(self, before, after):
        for slug, content in after.items():
            if before.get(slug) != content:
                write_atomic(self.defs / (slug + ".md"), content)
        for slug in before.keys() - after.keys():
            (self.defs / (slug + ".md")).unlink(missing_ok=True)

    def commit(self, agents, *, approved=False):
        validate(agents)
        previous = {a["id"]: a for a in self.state["agents"]}
        agents = [{k: a[k] for k in FIELDS} for a in agents]
        before = definitions(previous.values())
        after = definitions(agents)
        enabled = {a["id"] for a in agents if a["enabled"]}
        retired = set(self.state.get("retired", []))
        if self.runtime:
            retired.update(before.keys() - after.keys())
        verify = set()
        for a in agents:
            slug = a["id"]
            old = previous.get(slug)
            path = self.defs / (slug + ".md")
            if slug in retired:
                raise ValueError(
                    "This filename belongs to a removed agent. Choose a different name."
                )
            if not old and (path.exists() or path.is_symlink()):
                raise ValueError(
                    "This agent file already exists. Choose a different name."
                )
            if not self.runtime:
                continue
            if a["calendar"] or a["telegram"]:
                raise ValueError("Calendar and Telegram are unavailable in live mode.")
            if not a["model"]:
                raise ValueError(
                    "Choose a configured profile before starting live work."
                )
            if a["messages"] and (not old or a["messages"] != old["messages"]):
                raise ValueError("Live history is managed by ansi.")
            # Keep the conversation through a pause or a notes edit. A new
            # definition or a deliberate clear starts a fresh session.
            if (
                old
                and old.get("session")
                and (a["messages"] or not old["messages"])
                and agent_file(dict(old, enabled=a["enabled"])) == after[slug]
            ):
                a.update(session=old["session"], seen=old["seen"])
            if a["enabled"] and after[slug] != before.get(slug):
                verify.add(a["model"])

        if before == after:
            self._save(agents=agents, error=None)
            return self.snapshot()

        self.check_files()
        if self.runtime:
            if verify and not approved:
                raise ValueError(
                    "Review and approve live model use before enabling an agent."
                )
            if enabled:
                with tempfile.TemporaryDirectory(dir=self.home) as stage:
                    folder = Path(stage) / "agents"
                    folder.mkdir()
                    for slug, contents in after.items():
                        (folder / (slug + ".md")).write_text(contents, encoding="utf-8")
                    self.runtime.validate(Path(stage), enabled)
            for name in sorted(verify):
                self.runtime.check_model(name)
            self.check_files()

        # The runtime reloads explicitly. Roll back the managed files together
        # on I/O or activation failure, leaving the revision unchanged.
        try:
            self._write_files(before, after)
            if self.runtime:
                self.runtime.activate(enabled)
            self._save(agents=agents, retired=sorted(retired), error=None)
            self.startup_error = None
        except Exception:
            self._write_files(after, before)
            if self.runtime:
                self.runtime.activate(any(a["enabled"] for a in previous.values()))
            raise
        return self.snapshot()

    def reopen(self):
        if self.runtime and self.state["agents"]:
            try:
                self.check_files()
                self.runtime.activate(any(a["enabled"] for a in self.state["agents"]))
            except (OSError, ValueError):
                # An unavailable provider should not lock the owner out of the web app.
                self.startup_error = "Couldn’t start ansi. Check your profile and agent files, then restart Assistant."

    def chat(self, data):
        """Reserve a turn durably before invoking ansi. Never replay a pending prompt."""
        with self.lock:
            self.check_revision(data)
            agent = next(
                (x for x in self.state["agents"] if x["id"] == data["id"]), None
            )
            if not self.runtime or not agent or not agent["enabled"]:
                raise ValueError("This agent is unavailable.")
            text = data["prompt"].strip()
            if not text or len(text) > 4000:
                raise ValueError("Enter a message up to 4,000 characters.")
            self.check_files()
            if not self.runtime.status():
                raise ValueError("Runtime stopped. Restart Assistant to reconnect.")
            if not any(
                p["ready"] and p["name"] == agent["model"]
                for p in self.runtime.profiles()
            ):
                raise ValueError(
                    "This profile is unavailable. Check your model or sign in again."
                )
            session = agent.get("session")
            name = session or "assistant-" + secrets.token_hex(12)
            if not SESSION.fullmatch(name):
                raise ValueError("Invalid conversation.")
            item = dict(agent, session=name, seen=agent.get("seen", 0))
            agents = [item if a is agent else a for a in self.state["agents"]]
            self._save(
                agents=agents, pending={"id": item["id"], "prompt": text}, error=None
            )
            self.worker = threading.Thread(
                target=self._turn, args=(item, text, bool(session)), daemon=True
            )
            self.worker.start()
            return self.snapshot()

    def _turn(self, item, text, resume):
        try:
            self.runtime.turn(item["id"], item["session"], resume, text)
        except (ValueError, OSError):
            # A timeout or disconnect can leave work running. The journal
            # determines completion, including after a web service restart.
            pass
        finally:
            with self.lock:
                self.worker = None

    def refresh(self):
        """Read completed turns for this app's named sessions, including CLI follow-ups."""
        if (
            not self.runtime
            or self.worker
            or not any(a.get("session") for a in self.state["agents"])
        ):
            return self.snapshot()
        sessions = {s["name"]: s for s in self.runtime.sessions() if s["name"]}
        pending = self.state.get("pending")
        agents = []
        error = self.state.get("error")
        for a in self.state["agents"]:
            session = sessions.get(a.get("session"))
            waiting = pending and pending["id"] == a["id"]
            if session and session["agent"] != a["id"]:
                raise ValueError("The session no longer belongs to this agent.")
            if session and session["status"] in ("running", "queued", "waiting"):
                agents.append(a)
                continue
            turns = session["turns"] if session else 0
            seen = a.get("seen", 0)
            answered = False
            if turns > seen:
                messages = list(a["messages"])
                for number in range(seen + 1, turns + 1):
                    turn = self.runtime.read_turn(session["id"], number)
                    answered = bool(turn["a"]) and (
                        number != turns or session["status"] == "completed"
                    )
                    if answered:
                        messages.append(turn)
                a = dict(a, seen=turns, messages=messages)
            if waiting:
                if not answered:
                    error = {
                        "id": a["id"],
                        "message": "No completed reply. Check your model and runtime before sending again.",
                    }
                if not session:
                    a = {k: v for k, v in a.items() if k not in ("session", "seen")}
                pending = None
            agents.append(a)
        if agents != self.state["agents"] or pending != self.state.get("pending"):
            self._save(agents=agents, pending=pending, error=error)
        return self.snapshot()

    def cancel(self):
        pending = self.state.get("pending")
        if not pending or not self.runtime:
            raise ValueError("There is no turn to cancel.")
        agent = next(a for a in self.state["agents"] if a["id"] == pending["id"])
        self.runtime.cancel(agent["session"])
        return self.snapshot()


class Conflict(ValueError):
    """A second tab tried to edit an older revision."""
