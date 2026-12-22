"""Windows-only desktop tools: screen capture, mouse, keyboard, windows.

Wraps the primitives in `_win32_input.py`. Only loaded when
`tools.enable_windows_desktop` is true AND `platform.system() == "Windows"`.

Each tool is a thin dispatcher — the real Win32 work lives in
`_win32_input.py`, which was ported from the previous MCP incarnation
of Periscope.
"""

from __future__ import annotations

import base64
import io
import platform
from typing import Any, Dict, List

from ..config import Config
from . import Tool, Confirmer


if platform.system() != "Windows":  # pragma: no cover
    raise ImportError("desktop_windows is only available on Windows")

from . import _win32_input as w32  # noqa: E402


def _screenshot(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    # Returns a base64 string so it can ride inside tool-result text.
    img = w32.ImageGrab.grab(all_screens=True)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "screenshot.png (base64): " + base64.b64encode(buf.getvalue()).decode("ascii")


def _move_mouse(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    if not confirm(f"Move mouse to ({args.get('x')}, {args.get('y')})?"):
        return "REFUSED by user."
    return str(w32.move_mouse(int(args["x"]), int(args["y"])))


def _click(args: Dict[str, Any], cfg: Config, confirm: Confirmer) -> str:
    if not confirm(f"Click at ({args.get('x')}, {args.get('y')}) button={args.get('button', 'left')}?"):
        return "REFUSED by user."
    w32.click(int(args["x"]), int(args["y"]), str(args.get("button", "left")), int(args.get("count", 1)))
    return "ok"


SCREENSHOT_TOOL = Tool(
    name="screenshot",
    description="Capture the Windows desktop as a PNG, returned base64-encoded.",
    input_schema={"type": "object", "properties": {}},
    run=_screenshot,
)
MOUSE_MOVE_TOOL = Tool(
    name="mouse_move",
    description="Move the mouse cursor to (x, y). Prompts the user first.",
    input_schema={
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
        "required": ["x", "y"],
    },
    run=_move_mouse,
)
CLICK_TOOL = Tool(
    name="mouse_click",
    description="Click at (x, y) with button in {left,right,middle}. Prompts the user first.",
    input_schema={
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "button": {"type": "string"},
            "count": {"type": "integer"},
        },
        "required": ["x", "y"],
    },
    run=_click,
)


TOOLS: List[Tool] = [SCREENSHOT_TOOL, MOUSE_MOVE_TOOL, CLICK_TOOL]
