"""Shell tool: run a command, with a confirm prompt for anything unsafe.

Safety model:

- A command is eligible for auto-run only when it (a) starts with a
  prefix on `tools.shell_safe_prefixes`, (b) parses cleanly via
  `shlex.split` into a single argv, (c) contains no shell metacharacters
  (`;&|<>$()` and backticks, newlines, carriage returns), and (d) is
  free of C0/C1 control bytes.
  Auto-run commands execute with `shell=False` on the argv — the shell
  never interprets the string, so `ls; rm -rf ~` reaches the confirmer
  instead of running.
- A command containing any `tools.shell_blocklist` substring is refused
  outright — not even a confirm prompt can approve it.
- Anything else goes through the confirmer. The confirmer executes
  with `shell=True` (the user explicitly approved the exact text).

Secrets (`ANTHROPIC_API_KEY`) are scrubbed from the child environment
so a model-triggered `env` or `printenv` cannot exfiltrate them.

Output is capped at 16 KiB so a verbose command cannot blow the
context window.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from typing import Any, Dict, Optional, Tuple

from ..config import Config
from ..safety import redact
from . import Tool, Confirmer


MAX_OUTPUT_BYTES = 16 * 1024
DEFAULT_TIMEOUT = 60
# Metacharacters that let the shell do things the autorun gate can't
# see: compound commands, redirection, substitution.
_SHELL_META = set(";&|<>$()`\n\r")
# Control bytes (C0 except tab, plus DEL and C1). A model can slip these
# in to hide what it's actually asking the user to confirm.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def _has_shell_meta(command: str) -> bool:
    return any(ch in _SHELL_META for ch in command)


def _has_control_bytes(command: str) -> bool:
    return _CONTROL_RE.search(command) is not None


def _autorun_argv(command: str, prefixes) -> Optional[list]:
    """If `command` is eligible for auto-run, return its argv; else None.

    Returns None whenever the gate must fail open to the confirmer:
    shell metachars present, unparseable by shlex, or no prefix match
    once tokenised (argv[0] alone must match a prefix's leading token).
    """
    if _has_shell_meta(command) or _has_control_bytes(command):
        return None
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        return None
    if not argv:
        return None
    for prefix in prefixes:
        prefix_tokens = prefix.split()
        if not prefix_tokens:
            continue
        if argv[: len(prefix_tokens)] == prefix_tokens:
            return argv
    return None


def _hits_blocklist(command: str, blocklist) -> bool:
    for bad in blocklist:
        if bad in command:
            return True
    return False


def _scrub_env() -> Dict[str, str]:
    """A copy of os.environ without secrets we must never let a child see."""
    env = dict(os.environ)
    for key in list(env.keys()):
        if key in ("ANTHROPIC_API_KEY",) or key.endswith("_API_KEY") or key.endswith("_TOKEN"):
            env.pop(key, None)
    return env


def _run(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    command = str(args.get("command") or "").strip()
    if not command:
        return "ERROR: empty command."
    if _has_control_bytes(command):
        return "REFUSED: command contains control characters."
    timeout = int(args.get("timeout") or DEFAULT_TIMEOUT)
    if timeout <= 0 or timeout > 600:
        timeout = DEFAULT_TIMEOUT

    if _hits_blocklist(command, cfg.tools.shell_blocklist):
        return (
            "REFUSED (blocklist): the command contains a pattern on the "
            "shell blocklist. Edit config.toml if you really need this."
        )

    env = _scrub_env()
    autorun_argv = _autorun_argv(command, cfg.tools.shell_safe_prefixes)

    try:
        if autorun_argv is not None:
            proc = subprocess.run(
                autorun_argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        else:
            if not confirm(f"Run shell command?\n  $ {command}"):
                return "REFUSED by user."
            proc = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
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

    # Scrub obvious secret-shaped content before the model sees it —
    # an auto-run command may legitimately surface credentials in
    # passing (e.g. systemctl status for a service with env creds).
    stdout, stdout_kinds = redact(stdout)
    stderr, stderr_kinds = redact(stderr)
    kinds = sorted(set(stdout_kinds + stderr_kinds))

    parts = [f"exit_code: {proc.returncode}"]
    if stdout:
        parts.append(f"--- stdout ---\n{stdout.rstrip()}")
    if stderr:
        parts.append(f"--- stderr ---\n{stderr.rstrip()}")
    if truncated:
        parts.append("(output truncated at 16 KiB)")
    if kinds:
        parts.append(f"(Periscope redacted secret-shaped content: {', '.join(kinds)})")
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
    return _autorun_argv(command, cfg.tools.shell_safe_prefixes) is not None
