"""Single-writer workspace. Keep browser edits separate from live runtime state."""

import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from .journal import checkpoint
from .markdown import parse_agent
from .runtime import PROFILE, SESSION, Runtime
from .sources import Sources, fingerprints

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
    def __init__(self, path, cli=None, *, project=None, personal=None):
        self.sources = Sources(project, personal or Path.home()) if project else None
        self.sync_error = None
        self.journal_error = None
        self.home = path
        self.project = path / "workspace"
        self.defs = self.project / "agents"
        self.file = path / "state.json"
        self.lock = threading.RLock()
        self.runtime = Runtime(cli, path) if cli else None
        self.mode = "live" if cli else "demo"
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
            if self.state.get("sourceRoot"):
                if not self.sources or self.state["sourceRoot"] != str(
                    self.sources.local
                ):
                    raise ValueError(
                        "This data directory belongs to another project. Choose another --data."
                    )
                # Recover the last applied runtime snapshot before scanning for edits.
                for item in self.state["agents"]:
                    slug = item["id"]
                    if not SLUG.fullmatch(slug):
                        raise ValueError("Invalid cached agent filename.")
                    path = self.defs / (slug + ".md")
                    if path.is_symlink() or not path.is_file():
                        raise ValueError("Missing private runtime copy: " + slug)
                    raw = path.read_bytes()
                    if hashlib.sha256(raw).hexdigest() != item.pop("runtimeHash"):
                        raise ValueError("Private runtime copy changed: " + slug)
                    item.update({**parse_agent(slug, raw.decode()), **item})
            validate(self.state["agents"])
        else:
            write_atomic(self.file, json.dumps(self.state))

        if self.sources:
            bound = self.state.get("sourceRoot")
            if not bound:
                # Migrate existing UI definitions once. Never replace a project file.
                self.check_files()
                files = self.sources.read() if self.state["agents"] else {}
                legacy = definitions(self.state["agents"])
                missing = {k: v for k, v in legacy.items() if k not in files}
                if missing:
                    list(self.sources.apply(files, missing, write_atomic))
                self.state.update(
                    sourceRoot=str(self.sources.local),
                    sources=fingerprints(
                        {k: ("local", v.encode()) for k, v in missing.items()}
                    ),
                )
                write_atomic(self.file, self.serialize(self.state))

    def serialize(self, state):
        if self.sources:
            metadata = []
            for agent in state["agents"]:
                item = {
                    key: agent[key]
                    for key in (
                        "id",
                        "kind",
                        "notes",
                        "messages",
                        "telegram",
                        "session",
                        "sessionId",
                        "seen",
                    )
                    if key in agent
                }
                item["runtimeHash"] = hashlib.sha256(
                    agent_file(agent).encode()
                ).hexdigest()
                metadata.append(item)
            state = dict(state, agents=metadata)
        return json.dumps(state, ensure_ascii=False, indent=2)

    def journal(self):
        if self.runtime:
            return checkpoint(self.home / "sessions.sqlite", self.state.get("journal"))

    def verify_journal(self):
        try:
            self.journal()
        except (ValueError, OSError) as exc:
            self.journal_error = str(exc)
        return self.journal_error

    def sync(self):
        if not self.sources or self.state.get("pending") or self.verify_journal():
            return
        try:
            files = self.sources.read()
            stamps = fingerprints(files)
            known = self.state["sources"]
            if stamps != known:
                previous = {a["id"]: a for a in self.state["agents"]}
                agents = []
                for slug, (_, raw) in files.items():
                    old = previous.get(slug)
                    if old and stamps[slug] == known.get(slug):
                        agents.append(old)
                        continue
                    try:
                        agent = parse_agent(
                            slug, raw.decode("utf-8-sig").replace("\r\n", "\n")
                        )
                        validate([agent])
                    except (ValueError, KeyError, RecursionError) as exc:
                        raise ValueError(f"{slug}.md: {exc}") from exc
                    private = old or self.state.get("archive", {}).get(slug, {})
                    for key in ("notes", "messages", "kind", "telegram"):
                        if key in private:
                            agent[key] = private[key]
                    if self.runtime:
                        agent["enabled"] = False
                    agents.append(agent)
                self.commit(agents, incoming=files)
            if self.sync_error and self.runtime and stamps == known:
                self.check_files()
                self.runtime.activate(any(a["enabled"] for a in self.state["agents"]))
            self.sync_error = None
        except (ValueError, OSError, KeyError) as exc:
            self.sync_error = f"Check .ansi/agents/: {exc}"
            if self.runtime:
                try:
                    self.runtime.stop()
                    self.sync_error += " Live work stopped until fixed."
                except (OSError, ValueError) as stop:
                    self.sync_error += f" Could not stop runtime: {stop}"

    def snapshot(self):
        pending = self.state.get("pending")
        stalled = bool(pending and time.time() - pending.get("progress", 0) > 300)
        return {
            "stalled": stalled,
            **{
                k: v
                for k, v in self.state.items()
                if k not in ("archive", "sources", "sourceRoot", "journal")
            },
            "globalAgents": [
                k
                for k, v in self.state.get("sources", {}).items()
                if v.startswith("global:")
            ],
            "syncError": self.journal_error or self.sync_error,
            "live": bool(self.runtime),
            "busy": bool(self.state.get("pending")),
            "startupError": self.startup_error,
        }

    def check_revision(self, data):
        self.journal()
        if self.journal_error:
            raise Conflict(self.journal_error)
        self.sync()
        if self.sync_error:
            raise Conflict(self.sync_error)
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
        if self.runtime:
            state["journal"] = self.journal()
        text = self.serialize(state)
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

    def commit(self, agents, *, approved=False, incoming=None):
        self.journal()
        validate(agents)
        previous = {a["id"]: a for a in self.state["agents"]}
        agents = [{k: a[k] for k in FIELDS} for a in agents]
        before = definitions(previous.values())
        after = definitions(agents)
        enabled = {a["id"] for a in agents if a["enabled"]}
        retired = set(self.state.get("retired", []))
        archive = self.state.get("archive", {}).copy()
        metadata = {}
        changes = {}
        if self.sources:
            files = self.sources.read()
            if incoming is not None:
                if files != incoming:
                    raise Conflict("Files changed during refresh. Try again.")
                retired.difference_update(after)
            elif fingerprints(files) != self.state["sources"]:
                raise Conflict("Agent files changed. Reload before saving.")
            else:
                changes = {
                    k: after.get(k)
                    for k in before.keys() | after.keys()
                    if before.get(k) != after.get(k)
                }
                # Approving hand-written content does not reformat the source.
                for slug in list(changes):
                    if slug in files and changes[slug] is not None:
                        raw = files[slug][1].decode("utf-8-sig").replace("\r\n", "\n")
                        if agent_file(parse_agent(slug, raw)) == changes[slug]:
                            del changes[slug]
            for slug in before.keys() - after.keys():
                archive[slug] = {
                    k: previous[slug][k]
                    for k in ("messages", "notes", "kind", "telegram")
                }
            for slug in after:
                archive.pop(slug, None)
            waiting = set(self.state.get("awaitingApproval", [])) & after.keys()
            if self.runtime:
                if incoming is not None:
                    for slug, stamp in fingerprints(files).items():
                        if self.state["sources"].get(slug) != stamp:
                            waiting.add(slug)
                waiting.difference_update(enabled)
            metadata.update(
                archive=archive,
                sources=fingerprints(files),
                awaitingApproval=sorted(waiting),
            )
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
            if not a["model"] and (a["enabled"] or not self.sources):
                raise ValueError(
                    "Choose a configured profile before starting live work."
                )
            if (
                incoming is None
                and a["messages"]
                and (not old or a["messages"] != old["messages"])
            ):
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
                if "sessionId" in old:
                    a["sessionId"] = old["sessionId"]
            if a["enabled"] and after[slug] != before.get(slug):
                verify.add(a["model"])

        if before == after and not (self.runtime and self.sync_error):
            self._save(agents=agents, error=None, **metadata)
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
        written = []
        try:
            if self.sources:
                if self.sources.read() != files:
                    raise Conflict("Agent files changed. Reload before saving.")
                if changes:
                    written.extend(self.sources.apply(files, changes, write_atomic))
                    expected = files.copy()
                    for slug, content in changes.items():
                        if content is None:
                            expected.pop(slug)
                        else:
                            expected[slug] = "local", content.encode()
                    metadata["sources"] = fingerprints(expected)
            self._write_files(before, after)
            if self.runtime:
                self.runtime.activate(enabled)
            self._save(agents=agents, retired=sorted(retired), error=None, **metadata)
            self.startup_error = None
        except Exception:
            for path, original, content in reversed(written):
                if path.is_symlink() or (
                    path.read_bytes() if path.exists() else None
                ) != (content.encode() if content is not None else None):
                    continue
                if original is None:
                    path.unlink()
                else:
                    write_atomic(path, original.decode())
            self._write_files(after, before)
            if self.runtime:
                self.runtime.activate(any(a["enabled"] for a in previous.values()))
            raise
        return self.snapshot()

    def reopen(self):
        try:
            current = self.journal()
            if (
                self.runtime
                and not self.state.get("journal")
                and any(a.get("seen") for a in self.state["agents"])
            ):
                # Before the first upgrade checkpoint, match the saved conversation
                # with the existing journal before starting any scheduled work.
                if not current:
                    raise ValueError("Restore the missing journal before upgrading.")
                rows = {r["name"]: r for r in self.runtime.sessions()}
                for a in self.state["agents"]:
                    if a.get("seen"):
                        row = rows.get(a["session"])
                        if (
                            not row
                            or row["agent"] != a["id"]
                            or row["turns"] < a["seen"]
                        ):
                            raise ValueError(
                                "Cannot match existing conversations. Restore the original journal."
                            )
                self._save()
            elif current and not self.state.get("journal"):
                self._save()
        except (ValueError, OSError) as exc:
            self.journal_error = str(exc)
            return
        before = definitions(self.state["agents"])
        self.sync()
        if self.sync_error or before != definitions(self.state["agents"]):
            return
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
                agents=agents,
                pending={"id": item["id"], "prompt": text, "progress": time.time()},
                error=None,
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
        if self.verify_journal():
            return self.snapshot()
        try:
            return self._refresh()
        except (ValueError, OSError, KeyError) as exc:
            # Temporarily unavailable sessions must not consume the reservation.
            result = self.snapshot()
            result["syncError"] = str(exc)
            return result

    def _refresh(self):
        self.sync()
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
            if not session and a.get("session"):
                raise ValueError(
                    "Session missing. Check the journal. Assistant will keep waiting without resending."
                )
            if session and (
                session["turns"] < a.get("seen", 0)
                or (a.get("sessionId") and session["id"] != a["sessionId"])
            ):
                raise ValueError(
                    "Conversation history changed. Restore the matching journal before continuing."
                )
            if session and session["agent"] != a["id"]:
                raise ValueError("The session no longer belongs to this agent.")
            if session and session["status"] in ("running", "queued", "waiting"):
                if waiting:
                    evidence = [session["id"], session["status"], session["turns"]]
                    if pending.get("evidence") != evidence:
                        pending = dict(pending, evidence=evidence, progress=time.time())
                agents.append(a)
                continue
            turns = session["turns"] if session else 0
            seen = a.get("seen", 0)
            if waiting and turns == seen:
                raise ValueError("No new journal turn yet. Waiting without resending.")
            answered = False
            if turns > seen:
                messages = list(a["messages"])
                for number in range(seen + 1, turns + 1):
                    turn = self.runtime.read_turn(session["id"], number)
                    if (
                        waiting
                        and number == seen + 1
                        and turn["q"].strip() != pending["prompt"]
                    ):
                        raise ValueError(
                            "The journal reply belongs to a different prompt. Pending work was preserved."
                        )
                    answered = bool(turn["a"]) and (
                        number != turns or session["status"] == "completed"
                    )
                    if answered:
                        messages.append(turn)
                a = dict(a, seen=turns, sessionId=session["id"], messages=messages)
            if waiting:
                if not answered:
                    error = {
                        "id": a["id"],
                        "message": "No completed reply. Check your model and runtime before sending again.",
                    }
                pending = None
            agents.append(a)
        if agents != self.state["agents"] or pending != self.state.get("pending"):
            self._save(agents=agents, pending=pending, error=error)
        return self.snapshot()

    def dismiss(self):
        """End a stalled reservation only after an explicit review. Never replay it."""
        self.journal()
        pending = self.state.get("pending")
        if (
            self.journal_error
            or self.worker
            or not self.snapshot()["stalled"]
            or not self.runtime
        ):
            raise ValueError("Check the journal and wait for the worker to stop first.")
        agent = next(a for a in self.state["agents"] if a["id"] == pending["id"])
        session = next(
            (s for s in self.runtime.sessions() if s["name"] == agent["session"]), None
        )
        if session and (
            session["status"] in ("running", "queued", "waiting")
            or session["turns"] != agent.get("seen", 0)
        ):
            raise ValueError(
                "This session has work in progress or unread turns. Refresh before continuing."
            )
        if not session and agent.get("seen"):
            raise ValueError("Restore the missing session before continuing.")
        fresh = {
            k: v for k, v in agent.items() if k not in ("session", "seen", "sessionId")
        }
        self._save(
            agents=[fresh if a is agent else a for a in self.state["agents"]],
            pending=None,
            error={
                "id": agent["id"],
                "message": "Stopped waiting. The message was not resent.",
            },
        )
        return self.snapshot()

    def cancel(self):
        self.journal()
        pending = self.state.get("pending")
        if not pending or not self.runtime:
            raise ValueError("There is no turn to cancel.")
        agent = next(a for a in self.state["agents"] if a["id"] == pending["id"])
        self.runtime.cancel(agent["session"])
        return self.snapshot()


class Conflict(ValueError):
    """A second tab tried to edit an older revision."""
