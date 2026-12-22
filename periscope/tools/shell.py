"""Shell tool: run a command, with a confirm prompt for anything unsafe.

Safety model:

- A command whose text starts with any of `tools.shell_safe_prefixes`
  from the config auto-runs. The default list covers read-only
  inspection (ls, cat, ps, df, systemctl status, journalctl, git
  status/log/diff, docker ps/logs, ...).
- A command containing any `tools.shell_blocklist` substring is
  refused outright — not even a confirm prompt can approve it.
- Anything else goes through the confirmer. If the confirmer says no,
  the tool returns a short refusal to the model.

Output is capped at 16 KiB so a verbose command cannot blow the
context window. Exit code and truncation flag come back as plain text.
"""

from __future__ import annotations

import shlex
import subprocess
from typing import Any, Dict

from ..config import Config
from . import Tool, Confirmer


MAX_OUTPUT_BYTES = 16 * 1024
DEFAULT_TIMEOUT = 60


def _starts_with_safe_prefix(command: str, prefixes) -> bool:
    stripped = command.strip()
    for prefix in prefixes:
        if stripped == prefix or stripped.startswith(prefix + " "):
            return True
    return False


def _hits_blocklist(command: str, blocklist) -> bool:
    for bad in blocklist:
        if bad in command:
            return True
    return False


def _run(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    command = str(args.get("command") or "").strip()
    if not command:
        return "ERROR: empty command."
    timeout = int(args.get("timeout") or DEFAULT_TIMEOUT)
    if timeout <= 0 or timeout > 600:
        timeout = DEFAULT_TIMEOUT

    if _hits_blocklist(command, cfg.tools.shell_blocklist):
        return (
            f"REFUSED (blocklist): the command contains a pattern on the "
            f"shell blocklist. Edit config.toml if you really need this."
        )

    if not _starts_with_safe_prefix(command, cfg.tools.shell_safe_prefixes):
        if not confirm(f"Run shell command?\n  $ {command}"):
            return "REFUSED by user."

    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {timeout}s."
    except OSError as err:
        return f"ERROR: could not execute: {err}"

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    truncated = False
    if len(stdout) > MAX_OUTPUT_BYTES:
        stdout = stdout[:MAX_OUTPUT_BYTES]
        truncated = True
    if len(stderr) > MAX_OUTPUT_BYTES:
        stderr = stderr[:MAX_OUTPUT_BYTES]
        truncated = True

    parts = [f"exit_code: {proc.returncode}"]
    if stdout:
        parts.append(f"--- stdout ---\n{stdout.rstrip()}")
    if stderr:
        parts.append(f"--- stderr ---\n{stderr.rstrip()}")
    if truncated:
        parts.append("(output truncated at 16 KiB)")
    return "\n".join(parts) if parts else "(no output)"


TOOL = Tool(
    name="shell",
    description=(
        "Run a shell command on the machine Periscope is hosted on. "
        "Read-only inspection commands (ls, cat, ps, df, git status, "
        "systemctl status, journalctl, ...) auto-run; anything else "
        "will prompt the user before executing. Output is capped at "
        "16 KiB. Use for file listings, service status, log reading, "
        "running scripts the user has approved."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The shell command to run, exactly as it would be typed at a terminal.",
            },
            "timeout": {
                "type": "integer",
                "description": "Max seconds to wait (default 60, cap 600).",
            },
        },
        "required": ["command"],
    },
    run=_run,
)


# Shim so a future test or doctor command can poke the safe-prefix logic.
def is_safe(command: str, cfg: Config) -> bool:
    return _starts_with_safe_prefix(command, cfg.tools.shell_safe_prefixes)
