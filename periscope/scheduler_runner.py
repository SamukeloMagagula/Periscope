"""Background daemon that fires reminders at their time.

Run with `periscope schedule-runner`. Each tick:

  - Reads `reminders.json` under `$PERISCOPE_HOME`.
  - For every pending reminder whose `when` is <= now, print the alert
    and (on Linux with `notify-send`) also surface it as a desktop
    notification. Then mark `fired: true` and save.
  - Append the firing to `reminders.log` for later inspection.
  - Sleep for a short interval.

Deliberately simple: no cron, no signal handling beyond default. Run
under `systemd --user` or `nohup` or tmux on a server.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from .config import default_home


TICK_SECONDS = 20


def _reminders_path() -> Path:
    base = default_home()
    base.mkdir(parents=True, exist_ok=True)
    return base / "reminders.json"


def _log_path() -> Path:
    return default_home() / "reminders.log"


def _load() -> List[Dict[str, Any]]:
    path = _reminders_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(entries: List[Dict[str, Any]]) -> None:
    path = _reminders_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    tmp.replace(path)


def _notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        try:
            subprocess.run(
                ["notify-send", title, body],
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass


def _log(line: str) -> None:
    path = _log_path()
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _tick() -> None:
    entries = _load()
    now = datetime.now()
    changed = False
    for e in entries:
        if e.get("fired"):
            continue
        when_raw = str(e.get("when") or "")
        try:
            when = datetime.fromisoformat(when_raw)
        except ValueError:
            # Bad entry — mark fired so it doesn't haunt us.
            e["fired"] = True
            changed = True
            _log(f"{now.isoformat(timespec='seconds')}  skipped bad entry: {e}")
            continue
        if when <= now:
            e["fired"] = True
            changed = True
            text = str(e.get("text", ""))
            msg = f"⏰ {text}"
            print(msg, flush=True)
            _notify("Periscope reminder", text)
            _log(f"{now.isoformat(timespec='seconds')}  fired {e.get('id')}  {text}")
    if changed:
        _save(entries)


def run() -> int:
    print(f"Periscope reminder runner (tick={TICK_SECONDS}s, file={_reminders_path()})", flush=True)
    try:
        while True:
            try:
                _tick()
            except Exception as err:  # noqa: BLE001
                # Never let a single bad entry kill the runner.
                print(f"tick error: {err}", file=sys.stderr, flush=True)
            time.sleep(TICK_SECONDS)
    except KeyboardInterrupt:
        return 0
