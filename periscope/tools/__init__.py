"""Tool registry.

A tool is a `Tool` dataclass: schema + a Python callable that takes a
`dict` of arguments and the live `Config`, and returns a string that
is fed back to the model.

Tools confirm destructive actions with the user via the `Confirmer`
callable the agent passes in. The confirmer is per-session (CLI holds
a terminal prompter; a future web UI could prompt via the browser).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List

from ..config import Config
from ..providers import ToolSpec


Confirmer = Callable[[str], bool]


@dataclass
class Tool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    run: Callable[[Dict[str, Any], Config, Confirmer], str]

    def to_spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.name,
            description=self.description,
            input_schema=self.input_schema,
        )


def build_registry(cfg: Config) -> List[Tool]:
    """Return the tools that should be visible to the model for `cfg`."""
    from . import shell, files, notes, scheduler

    tools: List[Tool] = [
        shell.TOOL,
        files.READ_TOOL,
        files.WRITE_TOOL,
        files.LIST_TOOL,
        notes.NOTE_WRITE_TOOL,
        notes.NOTE_READ_TOOL,
        notes.NOTE_LIST_TOOL,
        scheduler.REMIND_ADD_TOOL,
        scheduler.REMIND_LIST_TOOL,
        scheduler.REMIND_REMOVE_TOOL,
    ]

    if cfg.tools.enable_windows_desktop:
        try:
            from . import desktop_windows

            tools.extend(desktop_windows.TOOLS)
        except Exception as err:
            # Not on Windows, or pywin32/PIL missing: skip silently.
            # The user can see this in `periscope doctor`.
            _ = err
    return tools
