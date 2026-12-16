"""Read the subset of YAML emitted by Assistant, without a package install."""

import json
import re


def scalar(value):
    value = value.strip()
    if value.startswith('"'):
        result, end = json.JSONDecoder().raw_decode(value)
        if value[end:].strip() and not value[end:].strip().startswith("#"):
            raise ValueError("Unexpected text after quoted value.")
        return result
    if value.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", value):
            raise ValueError("Invalid single-quoted value.")
        return value[1:-1].replace("''", "'")
    if not value or value[0] in "[{&*!|>#":
        raise ValueError("Expected a text value. Quote special characters.")
    return re.split(r"\s+#", value, 1)[0]


def parse_agent(slug, text):
    lines = text.split("\n")
    if lines[0].strip() != "---" or "---" not in lines[1:]:
        raise ValueError("Enclose the YAML header between two --- lines.")
    end = lines.index("---", 1)
    agent = {
        "id": slug,
        "name": slug,
        "instructions": "\n".join(lines[end + 1 :]).strip(),
        "enabled": True,
        "model": "",
        "schedule": "off",
        "time": "09:00",
        "timezone": "UTC",
        "kind": 3,
        "notes": "",
        "messages": [],
        "calendar": False,
        "telegram": False,
    }
    seen = set()
    section = None
    schedule = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError("Expected a key and colon in the header.")
        key = key.rstrip()
        value = value.strip()
        if key.startswith(" "):
            if (
                section == "plugins"
                and key == "  calendar"
                and value == "[read]"
                and not agent["calendar"]
            ):
                agent["calendar"] = True
                continue
            if section != "schedules" or key not in (
                "  - cron",
                "    timezone",
                "    catchup",
            ):
                raise ValueError("Unsupported schedule or plugin entry.")
            field = key.split()[-1]
            if field in schedule or (not schedule and field != "cron"):
                raise ValueError("Use one schedule starting with - cron.")
            schedule[field] = scalar(value)
            continue
        if key in seen:
            raise ValueError("Duplicate header field: " + key)
        seen.add(key)
        section = key
        if key in ("name", "model"):
            agent[key] = scalar(value)
        elif key == "enabled" and value in ("true", "false"):
            agent[key] = value == "true"
        elif key not in ("plugins", "schedules") or value:
            raise ValueError("Invalid or unsupported field: " + key)
    if "plugins" in seen and not agent["calendar"]:
        raise ValueError("Missing calendar grant.")
    if "schedules" in seen:
        match = re.fullmatch(
            r"([0-5]?\d) ([01]?\d|2[0-3]) \* \* (\*|1-5|1)", schedule.get("cron", "")
        )
        if not match or schedule.get("catchup", "latest") != "latest":
            raise ValueError(
                "Use a daily, weekdays or Monday schedule with latest catchup."
            )
        minute, hour, days = match.groups()
        agent.update(
            schedule={"*": "daily", "1-5": "weekdays", "1": "weekly"}[days],
            time=f"{int(hour):02}:{int(minute):02}",
            timezone=schedule.get("timezone", "UTC"),
        )
    return agent
