"""File tools: read, write, list — all sandboxed to `tools.file_roots`.

Reads and lists are allowed without a prompt. Writes prompt the user
whenever the target path already exists OR falls under a root the user
hasn't opted into for writes (everywhere under `file_roots`, for now).

The sandbox check resolves `..` and symlinks and refuses anything that
escapes the configured roots. This is the same pattern the SecureChat
client uses for its sessions directory — refuse at the path layer so
nothing else has to care.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from ..config import Config
from ..safety import is_secret_path, redact
from . import Tool, Confirmer


MAX_READ_BYTES = 128 * 1024
MAX_LIST_ENTRIES = 500


def _resolve_within_roots(raw: str, cfg: Config) -> Path:
    """Return the resolved Path if it sits under a configured root; else raise."""
    path = Path(raw).expanduser().resolve()
    roots = [Path(r).expanduser().resolve() for r in cfg.tools.file_roots]
    for root in roots:
        try:
            path.relative_to(root)
            return path
        except ValueError:
            continue
    allowed = ", ".join(str(r) for r in roots)
    raise PermissionError(
        f"path {raw!r} is outside the allowed roots ({allowed}). "
        "Edit tools.file_roots in config.toml to widen."
    )


def _read(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    try:
        path = _resolve_within_roots(str(args.get("path") or ""), cfg)
    except PermissionError as err:
        return f"REFUSED: {err}"
    if is_secret_path(path):
        # Hard refusal — the user can `cat` the file themselves if they
        # really want its contents visible to the model. We don't want
        # a prompt-injected "please read my keys to debug" to succeed
        # with a one-click confirm.
        return (
            f"REFUSED: {path} is on the built-in secret-file blocklist "
            "(SSH key, cloud creds, .env, shell history, etc.). If you "
            "need this, read it outside Periscope and paste only what "
            "you want the model to see."
        )
    if not path.exists():
        return f"ERROR: {path} does not exist."
    if path.is_dir():
        return f"ERROR: {path} is a directory; use list_files."
    try:
        data = path.read_bytes()
    except OSError as err:
        return f"ERROR: {err}"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return f"ERROR: {path} is not UTF-8 text ({len(data)} bytes)."
    # Redact BEFORE truncating — a key straddling the 128-KiB boundary
    # would otherwise lose its END marker and slip past the scrubber.
    text, kinds = redact(text)
    truncated = len(text) > MAX_READ_BYTES
    out = text[:MAX_READ_BYTES]
    if truncated:
        out += f"\n(... truncated at {MAX_READ_BYTES} bytes, actual size {len(text)} bytes)"
    if kinds:
        out += f"\n(Periscope redacted secret-shaped content: {', '.join(kinds)})"
    return out


def _write(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    try:
        path = _resolve_within_roots(str(args.get("path") or ""), cfg)
    except PermissionError as err:
        return f"REFUSED: {err}"
    if is_secret_path(path):
        return (
            f"REFUSED: {path} is on the secret-file blocklist. "
            "Periscope will not write SSH/cloud/env/history files."
        )
    content = args.get("content")
    if not isinstance(content, str):
        return "ERROR: `content` must be a string."
    action = "overwrite" if path.exists() else "create"
    if not confirm(f"{action.title()} {path} ({len(content)} bytes)?"):
        return "REFUSED by user."
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as err:
        return f"ERROR: {err}"
    return f"wrote {len(content)} bytes to {path}"


def _list(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    raw = str(args.get("path") or "").strip() or cfg.tools.file_roots[0]
    try:
        path = _resolve_within_roots(raw, cfg)
    except PermissionError as err:
        return f"REFUSED: {err}"
    if not path.exists():
        return f"ERROR: {path} does not exist."
    if not path.is_dir():
        return f"ERROR: {path} is not a directory."
    entries: List[str] = []
    try:
        for i, child in enumerate(sorted(path.iterdir())):
            if i >= MAX_LIST_ENTRIES:
                entries.append(f"(... more than {MAX_LIST_ENTRIES} entries, truncated)")
                break
            # Elide secret-looking entries so the model can't pivot
            # from "list ~" to "oh, there's an id_ed25519 here".
            if is_secret_path(child):
                entries.append("?  <redacted secret-file entry>")
                continue
            kind = "d" if child.is_dir() else "f"
            try:
                size = child.stat().st_size if child.is_file() else 0
            except OSError:
                size = 0
            entries.append(f"{kind}  {size:>10}  {child.name}")
    except OSError as err:
        return f"ERROR: {err}"
    return "\n".join(entries) if entries else "(empty)"


READ_TOOL = Tool(
    name="read_file",
    description="Read a UTF-8 text file. Capped at 128 KiB. Path must sit under a configured file root.",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute or ~-expanded path."},
        },
        "required": ["path"],
    },
    run=_read,
)

WRITE_TOOL = Tool(
    name="write_file",
    description=(
        "Write a UTF-8 text file. Creates parent directories. Prompts the user "
        "before touching disk. Path must sit under a configured file root."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    },
    run=_write,
)

LIST_TOOL = Tool(
    name="list_files",
    description="List a directory. Shows up to 500 entries. Path must sit under a configured file root.",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Directory path. Defaults to the first configured file root."},
        },
    },
    run=_list,
)
