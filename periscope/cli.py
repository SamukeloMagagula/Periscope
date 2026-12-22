"""CLI entrypoints: `periscope chat`, `periscope init`, `periscope doctor`,
`periscope schedule-runner`.

Chat is a line-based REPL. The prompt is read with `input()` so it
works over SSH, inside tmux/screen, and in dumb terminals. Colour
output uses plain ANSI escapes — no Rich/Click dependency — so the
CLI drops into a container without pulling the world.
"""

from __future__ import annotations

import argparse
import os
import platform
import stat
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from . import __version__
from .agent import Agent
from .config import Config, config_path, default_home, load_config, write_starter_config


def _tighten_home() -> None:
    home = default_home()
    home.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        return
    try:
        mode = stat.S_IMODE(home.stat().st_mode)
        if mode != 0o700:
            os.chmod(home, 0o700)
        cfg = config_path(home)
        if cfg.exists():
            cmode = stat.S_IMODE(cfg.stat().st_mode)
            if cmode != 0o600:
                os.chmod(cfg, 0o600)
    except OSError:
        pass


# --- small ANSI helpers ----------------------------------------------------


def _supports_color() -> bool:
    if not sys.stdout.isatty():
        return False
    return os.environ.get("TERM") != "dumb"


def _ansi(code: str, text: str) -> str:
    if not _supports_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def _dim(text: str) -> str:
    return _ansi("2", text)


def _bold(text: str) -> str:
    return _ansi("1", text)


def _blue(text: str) -> str:
    return _ansi("34", text)


def _green(text: str) -> str:
    return _ansi("32", text)


def _yellow(text: str) -> str:
    return _ansi("33", text)


# --- terminal confirmer ----------------------------------------------------


def _visible(text: str) -> str:
    """Render model-supplied text safely for the confirm prompt.

    Escapes every byte that could move the cursor, re-colour the
    terminal, inject keystrokes, or hide half the command: C0 controls
    other than tab/newline, DEL, C1, and Unicode bidi overrides.
    The user must see exactly what is about to run.
    """
    out = []
    for ch in text:
        cp = ord(ch)
        if ch in ("\n", "\t"):
            out.append(ch)
        elif cp < 0x20 or cp == 0x7F or 0x80 <= cp <= 0x9F:
            out.append(f"\\x{cp:02x}")
        elif cp in (0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069):
            out.append(f"\\u{cp:04x}")
        else:
            out.append(ch)
    return "".join(out)


def terminal_confirm(prompt: str) -> bool:
    safe = _visible(prompt)
    print(_yellow("confirm> ") + safe)
    try:
        resp = input(_yellow("confirm> ") + "[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return resp in ("y", "yes")


# --- subcommands -----------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    path = write_starter_config()
    _tighten_home()
    if path.read_text(encoding="utf-8").strip().startswith("# Periscope config"):
        print(f"Wrote starter config to {path}")
    else:
        print(f"Config already exists at {path}")
    (default_home() / "reminders.json").touch(exist_ok=True)
    notes = Path(load_config().tools.notes_dir).expanduser()
    notes.mkdir(parents=True, exist_ok=True)
    print(f"Notes dir: {notes}")
    print()
    print("Next steps:")
    print("  export ANTHROPIC_API_KEY=...   (for the Claude provider)")
    print("  periscope chat")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config()
    print(_bold("Periscope doctor"))
    print(f"  version:        {__version__}")
    print(f"  platform:       {platform.system()} ({platform.release()})")
    print(f"  config path:    {config_path()}")
    print(f"  provider:       {cfg.provider.name} ({cfg.provider.model})")
    if cfg.provider.name == "claude":
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        print(f"  ANTHROPIC_API_KEY: {'set' if key else _yellow('NOT SET')}")
    print(f"  file_roots:     {cfg.tools.file_roots}")
    print(f"  notes_dir:      {cfg.tools.notes_dir}")
    print(f"  windows_desktop:  {cfg.tools.enable_windows_desktop}")
    if cfg.tools.enable_windows_desktop and platform.system() != "Windows":
        print(_yellow("  (enabled in config but host is not Windows; tool will be skipped)"))
    reminders = default_home() / "reminders.json"
    print(f"  reminders file:   {reminders}  ({'exists' if reminders.exists() else 'missing'})")
    audit_file = default_home() / "audit.jsonl"
    print(f"  audit log:        {audit_file}  ({'exists' if audit_file.exists() else 'missing'})")
    print(f"  shell autorun:    {len(cfg.tools.shell_safe_prefixes)} safe prefixes (everything else confirms)")
    print(f"  secret blocklist: active (SSH/cloud/.env/history files refused; secret-shaped content redacted)")
    return 0


def _tool_call_printer():
    def on_tool_call(name: str, arg_dict: Dict[str, Any]) -> None:
        preview = ", ".join(f"{k}={v!r}" for k, v in arg_dict.items() if k != "content")
        if len(preview) > 120:
            preview = preview[:117] + "..."
        print(_dim(f"  ⟶ {_visible(name)}({_visible(preview)})"))

    def on_tool_result(name: str, result: str) -> None:
        shown = result
        if len(shown) > 400:
            shown = shown[:400] + f"... (+{len(result) - 400} chars)"
        for line in _visible(shown).splitlines():
            print(_dim(f"    {line}"))

    return on_tool_call, on_tool_result


class _StreamPrinter:
    """Prints streamed text under a prefix, emitting the prefix on the
    first chunk and a newline when the turn settles."""

    def __init__(self, prefix: str) -> None:
        self._prefix = prefix
        self._started = False

    def on_chunk(self, chunk: str) -> None:
        if not chunk:
            return
        if not self._started:
            sys.stdout.write(self._prefix)
            self._started = True
        sys.stdout.write(_visible(chunk))
        sys.stdout.flush()

    def flush_newline(self) -> None:
        if self._started:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._started = False


def cmd_chat(args: argparse.Namespace) -> int:
    cfg = load_config()
    _tighten_home()

    on_tool_call, on_tool_result = _tool_call_printer()
    stream = _StreamPrinter(_green("periscope> "))

    try:
        agent = Agent(
            cfg=cfg,
            confirmer=terminal_confirm,
            on_tool_call=on_tool_call,
            on_tool_result=on_tool_result,
            on_text_chunk=stream.on_chunk,
        )
    except RuntimeError as err:
        print(_yellow(f"error: {err}"))
        return 2

    print(_bold(f"Periscope {__version__}") + _dim(f"  provider={cfg.provider.name}  model={cfg.provider.model}"))
    if cfg.provider.name == "claude":
        print(_yellow(
            "notice: messages and tool output are sent to Anthropic to generate replies. "
            "SSH keys, .env files and shell history are blocked by default; "
            "secret-shaped content in reads/commands is redacted. Use the Ollama "
            "provider in config.toml for a fully local setup."
        ))
    print(_dim("Ctrl-D or /quit to exit. /tools to list available tools. /audit tails the audit log."))
    while True:
        try:
            line = input(_blue("you> "))
        except (EOFError, KeyboardInterrupt):
            print()
            break
        text = line.strip()
        if not text:
            continue
        if text in ("/quit", "/exit"):
            break
        if text == "/tools":
            for t in agent.tools:
                print(f"  {t.name:<20} {t.description.splitlines()[0]}")
            continue
        if text == "/audit":
            audit_path = default_home() / "audit.jsonl"
            if not audit_path.exists():
                print(_dim("(no audit entries yet)"))
                continue
            try:
                lines = audit_path.read_text(encoding="utf-8").splitlines()[-20:]
            except OSError as err:
                print(_yellow(f"error: {err}"))
                continue
            for line in lines:
                print(_dim(line))
            continue
        try:
            agent.ask(text)
        except KeyboardInterrupt:
            print(_yellow("\n(interrupted)"))
            continue
        except Exception as err:  # noqa: BLE001
            print(_yellow(f"error: {err}"))
            continue
        finally:
            stream.flush_newline()
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    """One-shot: `periscope ask "prompt"` or `echo prompt | periscope ask`.

    Runs a single user turn and exits with the model's reply on stdout.
    Scriptable: no REPL, no colour by default when stdout isn't a TTY.

    With no `--yes`, any tool call that would need the confirm prompt
    (i.e. not in `shell_safe_prefixes`) is auto-declined — the model
    gets a "REFUSED by user" result so it can still produce a reply.
    """
    cfg = load_config()
    _tighten_home()

    prompt_parts = args.prompt or []
    prompt = " ".join(prompt_parts).strip()
    if not prompt:
        if sys.stdin.isatty():
            print("usage: periscope ask \"<prompt>\"", file=sys.stderr)
            return 2
        prompt = sys.stdin.read().strip()
    if not prompt:
        print("error: empty prompt", file=sys.stderr)
        return 2

    auto_yes = bool(args.yes)

    def confirm(prompt: str) -> bool:
        # `-y` is an allowlist, not a denylist. Only note overwrites
        # (targets inside `tools.notes_dir`, already sandboxed) auto-
        # approve under it. A shell confirm, a filesystem write, or
        # anything new a future tool adds must still be declined —
        # otherwise `-y` would let a model-triggered write into
        # `~/.bashrc`, `.git/hooks/pre-commit`, a systemd user unit or
        # a PowerShell profile land unseen and give it persistence.
        # If a script truly needs such a write, run `periscope chat`
        # once, approve it interactively, and script the follow-ups.
        if not auto_yes:
            return False
        return prompt.startswith("Overwrite note ")

    stream = _StreamPrinter("")
    on_tool_call, on_tool_result = _tool_call_printer()
    if args.quiet:
        on_tool_call = lambda name, arg_dict: None  # noqa: E731
        on_tool_result = lambda name, result: None  # noqa: E731

    try:
        agent = Agent(
            cfg=cfg,
            confirmer=confirm,
            on_tool_call=on_tool_call,
            on_tool_result=on_tool_result,
            on_text_chunk=stream.on_chunk if args.stream else None,
        )
    except RuntimeError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    try:
        reply = agent.ask(prompt)
    except Exception as err:  # noqa: BLE001
        print(f"error: {err}", file=sys.stderr)
        return 1
    if args.stream:
        stream.flush_newline()
    else:
        # Same escape-sequence scrubbing as the streaming path, so a
        # reply that smuggles CSI/OSC/bidi can't repaint the terminal.
        print(_visible(reply))
    return 0


def cmd_schedule_runner(args: argparse.Namespace) -> int:
    from .scheduler_runner import run

    return run()


# --- entry -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="periscope", description="Personal AI assistant.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write a starter config").set_defaults(func=cmd_init)
    sub.add_parser("doctor", help="show config and environment").set_defaults(func=cmd_doctor)
    sub.add_parser("chat", help="interactive chat").set_defaults(func=cmd_chat)
    ask = sub.add_parser("ask", help="one-shot: run a single prompt and exit")
    ask.add_argument("prompt", nargs="*", help="prompt text (joined by spaces; falls back to stdin)")
    ask.add_argument("-y", "--yes", action="store_true", help="auto-approve tool confirmations (use sparingly)")
    ask.add_argument("-q", "--quiet", action="store_true", help="suppress tool-call trace")
    ask.add_argument("--stream", action="store_true", help="print the reply as it streams in")
    ask.set_defaults(func=cmd_ask)
    sub.add_parser("schedule-runner", help="fire reminders at their time (run as a daemon)").set_defaults(
        func=cmd_schedule_runner
    )
    return p


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
