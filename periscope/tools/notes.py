"""Notes: a Markdown directory the assistant reads from and writes to.

Notes live under `tools.notes_dir`. One file per note, slug-filename.
Appends are the common case (daily log, meeting summary) so there's a
dedicated `append_note` as well as a `write_note` that overwrites.

Deliberately simple on purpose: no front-matter, no index. The dir is
just Markdown files you can also browse yourself.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from ..config import Config
from . import Tool, Confirmer


MAX_NOTE_LIST = 200
MAX_NOTE_READ_BYTES = 128 * 1024


_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _slugify(title: str) -> str:
    slug = _SLUG_RE.sub("-", title.strip()).strip("-").lower()
    return slug[:80] or "untitled"


def _notes_root(cfg: Config) -> Path:
    path = Path(cfg.tools.notes_dir).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _note_path(cfg: Config, name: str) -> Path:
    root = _notes_root(cfg)
    slug = _slugify(name)
    if not slug.endswith(".md"):
        slug = slug + ".md"
    path = (root / slug).resolve()
    # Refuse anything that climbs out of the notes root.
    try:
        path.relative_to(root.resolve())
    except ValueError:
        raise PermissionError(f"note name {name!r} escapes notes dir")
    return path


def _write_note(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    name = str(args.get("name") or "").strip()
    content = args.get("content")
    append = bool(args.get("append", False))
    if not name or not isinstance(content, str):
        return "ERROR: need `name` and string `content`."
    try:
        path = _note_path(cfg, name)
    except PermissionError as err:
        return f"REFUSED: {err}"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    if append and path.exists():
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n\n## {stamp}\n\n{content}\n")
        return f"appended to {path.name}"
    if path.exists():
        # Overwriting discards the current contents; the user has to
        # opt in before we clobber a note they may have edited.
        if not confirm(f"Overwrite note {path.name}? ({path.stat().st_size} bytes will be replaced)"):
            return "REFUSED by user."
    path.write_text(content.rstrip() + "\n", encoding="utf-8")
    return f"wrote {path.name} ({len(content)} bytes)"


def _read_note(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    name = str(args.get("name") or "").strip()
    try:
        path = _note_path(cfg, name)
    except PermissionError as err:
        return f"REFUSED: {err}"
    if not path.exists():
        return f"ERROR: no note {path.name!r}."
    data = path.read_bytes()
    if len(data) > MAX_NOTE_READ_BYTES:
        return data[:MAX_NOTE_READ_BYTES].decode("utf-8", errors="replace") + "\n(... truncated)"
    return data.decode("utf-8", errors="replace")


def _list_notes(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    root = _notes_root(cfg)
    files = sorted(root.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "(no notes)"
    lines: List[str] = []
    for i, f in enumerate(files):
        if i >= MAX_NOTE_LIST:
            lines.append(f"(... {len(files) - MAX_NOTE_LIST} more)")
            break
        mtime = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        lines.append(f"{mtime}  {f.name}")
    return "\n".join(lines)


NOTE_WRITE_TOOL = Tool(
    name="write_note",
    description=(
        "Create or overwrite a note under the notes directory. Pass "
        "`append: true` to add a timestamped section to an existing note "
        "instead of overwriting."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Note name (slugified; `.md` appended if missing)."},
            "content": {"type": "string"},
            "append": {"type": "boolean"},
        },
        "required": ["name", "content"],
    },
    run=_write_note,
)

NOTE_READ_TOOL = Tool(
    name="read_note",
    description="Read a note by name.",
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
    },
    run=_read_note,
)

NOTE_LIST_TOOL = Tool(
    name="list_notes",
    description="List notes, newest first.",
    input_schema={"type": "object", "properties": {}},
    run=_list_notes,
)
