"""Reminder scheduler.

A reminder is a dict stored on disk at `$PERISCOPE_HOME/reminders.json`:

    { "id": "<uuid>", "when": "<ISO-8601 local time>", "text": "...",
      "fired": false, "created_at": "<ISO-8601>" }

The scheduler *tools* here only read/write that file. A separate
`scheduler_runner` process watches the file and fires reminders at
their time (writes to a `reminders.log` the user can tail, or shells
out to `notify-send` if available).

Parsing: accepts absolute ISO-8601 (`2026-12-22T14:30`) or a short
natural form the LLM is likely to emit — `in 10 minutes`, `in 2h`,
`tomorrow 09:00`, `18:00` (today or next day if past).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import Config, default_home
from . import Tool, Confirmer


def _reminders_path(cfg: Config) -> Path:
    # Config object doesn't carry its own home, so we read PERISCOPE_HOME here.
    base = default_home()
    base.mkdir(parents=True, exist_ok=True)
    return base / "reminders.json"


def _load(cfg: Config) -> List[Dict[str, Any]]:
    path = _reminders_path(cfg)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(cfg: Config, reminders: List[Dict[str, Any]]) -> None:
    path = _reminders_path(cfg)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(reminders, indent=2), encoding="utf-8")
    tmp.replace(path)


def parse_when(raw: str, now: Optional[datetime] = None) -> datetime:
    """Return the datetime a reminder-when string refers to. Raises ValueError."""
    now = now or datetime.now()
    s = raw.strip().lower()
    if not s:
        raise ValueError("empty time")

    # `in N (seconds|minutes|hours|days)` or `in Ns/Nm/Nh/Nd`
    m = re.fullmatch(r"in\s+(\d+)\s*(s|sec|secs|seconds|m|min|mins|minutes|h|hr|hrs|hours|d|day|days)", s)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        if unit.startswith("s"):
            return now + timedelta(seconds=n)
        if unit.startswith("m"):
            return now + timedelta(minutes=n)
        if unit.startswith("h"):
            return now + timedelta(hours=n)
        return now + timedelta(days=n)

    # `tomorrow HH:MM`
    m = re.fullmatch(r"tomorrow\s+(\d{1,2}):(\d{2})", s)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        target = (now + timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return target

    # `HH:MM` → today, or tomorrow if past
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target

    # ISO-8601 (bare or with T)
    try:
        return datetime.fromisoformat(raw)
    except ValueError as err:
        raise ValueError(
            f"could not parse time {raw!r}; try 'in 10 minutes', 'tomorrow 09:00', '18:00' or ISO-8601"
        ) from err


def _add(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    when_raw = str(args.get("when") or "")
    text = str(args.get("text") or "").strip()
    if not when_raw or not text:
        return "ERROR: need `when` and `text`."
    try:
        when = parse_when(when_raw)
    except ValueError as err:
        return f"ERROR: {err}"
    reminders = _load(cfg)
    entry = {
        "id": uuid.uuid4().hex[:8],
        "when": when.isoformat(timespec="minutes"),
        "text": text,
        "fired": False,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    reminders.append(entry)
    _save(cfg, reminders)
    return f"reminder {entry['id']} set for {entry['when']}: {text}"


def _list(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    reminders = sorted(_load(cfg), key=lambda r: r.get("when", ""))
    if not reminders:
        return "(no reminders)"
    lines: List[str] = []
    for r in reminders:
        state = "fired" if r.get("fired") else "pending"
        lines.append(f"{r.get('id', '?')}  [{state:>7}]  {r.get('when', '?')}  {r.get('text', '')}")
    return "\n".join(lines)


def _remove(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    rid = str(args.get("id") or "").strip()
    if not rid:
        return "ERROR: need `id`."
    reminders = _load(cfg)
    before = len(reminders)
    reminders = [r for r in reminders if r.get("id") != rid]
    if len(reminders) == before:
        return f"ERROR: no reminder with id {rid!r}."
    _save(cfg, reminders)
    return f"removed reminder {rid}."


REMIND_ADD_TOOL = Tool(
    name="add_reminder",
    description=(
        "Schedule a reminder. `when` accepts 'in 10 minutes', "
        "'tomorrow 09:00', '18:00' (today or next), or ISO-8601."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "when": {"type": "string"},
            "text": {"type": "string"},
        },
        "required": ["when", "text"],
    },
    run=_add,
)

REMIND_LIST_TOOL = Tool(
    name="list_reminders",
    description="List all reminders, pending and fired, soonest first.",
    input_schema={"type": "object", "properties": {}},
    run=_list,
)

REMIND_REMOVE_TOOL = Tool(
    name="remove_reminder",
    description="Delete a reminder by its id (from list_reminders).",
    input_schema={
        "type": "object",
        "properties": {"id": {"type": "string"}},
        "required": ["id"],
    },
    run=_remove,
)
