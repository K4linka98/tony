"""Tony Vision & Action — MCP server (stdio).

Gives any MCP-compatible AI agent "eyes" (screenshots) and "arms" (mouse and
keyboard), plus a local learning memory of what worked.

Run:  ``tony-mcp``  (or ``python -m tony_mcp``)

IMPORTANT: stdout is the MCP protocol channel. Never ``print()`` here —
everything goes through ``logging`` to stderr.
"""

from __future__ import annotations

import logging
import os
import sys
import time
import types
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from tony_mcp import __version__, clipboard, imaging, uinput_backend
from tony_mcp.capture import grab_monitor, list_monitors
from tony_mcp.memory import TrajectoryStore
from tony_mcp.window import active_window

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
LOGGER = logging.getLogger("tony_mcp.server")

# --- limits (all inputs are validated against these) -------------------------
MIN_RESIZE, MAX_RESIZE = 0.1, 1.0
MAX_DURATION = 5.0
MAX_CLICKS = 3
MAX_SCROLL = 100
MAX_TEXT = 5000
MAX_INTERVAL = 1.0
MAX_KEYS = 4
MAX_WAIT = 30.0
MIN_CROP = 8
MAX_ZOOM = 4.0
MAX_PASTE = 100_000
ACTION_PAUSE = 0.05  # seconds pyautogui waits after each call

Button = Literal["left", "right", "middle"]
T = TypeVar("T")


def _server_classes() -> tuple[type, type, type]:
    """mcp 2.x calls it MCPServer; mcp 1.x called it FastMCP. Accept both."""
    try:
        from mcp.server.mcpserver import Image, MCPServer
        from mcp.server.mcpserver.exceptions import ToolError

        return MCPServer, Image, ToolError
    except ImportError:
        from mcp.server.fastmcp import FastMCP, Image
        from mcp.server.fastmcp.exceptions import ToolError

        return FastMCP, Image, ToolError


# ToolError = an error whose message is shown to the AI (so it can fix its call).
ServerClass, McpImage, ToolError = _server_classes()

_GUI: Any = None
ENV_INPUT = "TONY_MCP_INPUT"  # auto (default) | pyautogui | uinput


def input_backend_name() -> str:
    """Which backend moves the mouse/keyboard: uinput on Linux Wayland (when allowed), else pyautogui."""
    choice = os.environ.get(ENV_INPUT, "auto").strip().lower()
    if choice in {"pyautogui", "uinput"}:
        return choice
    return "uinput" if uinput_backend.is_wayland() and uinput_backend.available() else "pyautogui"


NO_DISPLAY = ("No graphical display: the MCP server was started without DISPLAY/WAYLAND_DISPLAY. "
              "Pass the desktop session environment to the server (most clients do by default).")


def gui() -> Any:
    """The input backend (lazy, fail-safe ON): uinput on Linux Wayland, else pyautogui.

    pyautogui imports ``mouseinfo``, which exits when tkinter is missing; a stub avoids it.
    """
    global _GUI
    if _GUI is None and input_backend_name() == "uinput":
        box = list_monitors()[0]
        _GUI = uinput_backend.UinputGui((box["width"], box["height"]), clipboard.set_text)
    if _GUI is None:
        if "mouseinfo" not in sys.modules:
            stub = types.ModuleType("mouseinfo")
            stub.MouseInfoWindow = lambda *a, **k: None  # type: ignore[attr-defined]
            sys.modules["mouseinfo"] = stub
        try:
            import pyautogui
        except KeyError as exc:  # Xlib reads os.environ["DISPLAY"]
            raise RuntimeError(NO_DISPLAY) from exc

        pyautogui.FAILSAFE = True  # slam the mouse into a screen corner to abort
        pyautogui.PAUSE = ACTION_PAUSE
        _GUI = pyautogui
    return _GUI


# --- validation helpers -------------------------------------------------------
def _clamp(value: float, low: float, high: float, name: str) -> float:
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


def validate_point(x: int, y: int) -> tuple[int, int]:
    """Reject coordinates outside the current screen before touching the mouse."""
    width, height = gui().size()
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError(
            f"Point ({x}, {y}) is outside the screen ({width}x{height}). "
            "If you measured it on a resized screenshot, divide by resize_factor."
        )
    return x, y


def validate_keys(keys: list[str]) -> list[str]:
    if not 1 <= len(keys) <= MAX_KEYS:
        raise ValueError(f"keys needs 1 to {MAX_KEYS} entries, got {len(keys)}")
    normalized = [key.strip().lower() for key in keys]
    valid = set(gui().KEYBOARD_KEYS)
    unknown = [key for key in normalized if key not in valid]
    if unknown:
        raise ValueError(f"Unknown key(s): {unknown}. Examples: enter, tab, ctrl, alt, shift, f5, a")
    return normalized


CURSOR_TOLERANCE = 3  # pixels

WAYLAND_HINT = (
    "The cursor did not reach the target. On Wayland pyautogui only controls XWayland windows: "
    "give the user write access to /dev/uinput (group 'input') so Tony uses its virtual mouse, "
    "or log in with an X11 session. An antivirus 'BadUSB' protection can also block virtual devices."
)


def _with_cursor_check(result: dict[str, Any], x: int, y: int) -> dict[str, Any]:
    """Return a NEW result dict; adds ok=False + warning when the cursor is not at (x, y)."""
    real_x, real_y = gui().position()
    if abs(real_x - x) <= CURSOR_TOLERANCE and abs(real_y - y) <= CURSOR_TOLERANCE:
        return {**result, "cursor": [real_x, real_y]}
    return {**result, "ok": False, "cursor": [real_x, real_y], "warning": WAYLAND_HINT}


# --- tracking: every tool call is logged (metadata only) -----------------------

STORE = TrajectoryStore()


def _tracked(tool: str, params: dict[str, Any], action: Callable[[], T]) -> T:
    """Run ``action``, log the outcome to tony_actions.jsonl and report errors to the AI.

    Every failure becomes a ToolError so the AI reads the real reason
    (e.g. "Point is outside the screen") instead of a generic message.
    """
    started = time.perf_counter()
    try:
        result = action()
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        STORE.log_action(tool, params, success=False, error=str(exc), duration_ms=elapsed)
        LOGGER.warning("%s failed: %s", tool, exc)
        failsafe = getattr(_GUI, "FailSafeException", None)
        if isinstance(failsafe, type) and isinstance(exc, failsafe):
            raise ToolError("Aborted by the user: mouse moved to a screen corner (fail-safe).") from exc
        raise ToolError(f"{tool} failed: {exc}") from exc
    elapsed = int((time.perf_counter() - started) * 1000)
    STORE.log_action(tool, params, success=True, duration_ms=elapsed)
    return result


# --- the server --------------------------------------------------------------

mcp = ServerClass("tony-vision-action")


@mcp.tool()
def get_screen_info() -> dict[str, Any]:
    """Return the screen resolution and the current mouse cursor position.

    Call this first: every coordinate used by the mouse tools is in these
    real screen pixels (origin (0, 0) = top-left corner).
    Returns: {"width", "height", "cursor_x", "cursor_y", "monitors"} where
    monitors[0] = all screens combined and monitors[1..N] = each screen
    (use the index as ``monitor_index`` in take_screenshot).
    """

    def run() -> dict[str, Any]:
        width, height = gui().size()
        cursor_x, cursor_y = gui().position()
        try:
            monitors = [{"index": i, **box} for i, box in enumerate(list_monitors())]
        except Exception as exc:  # no display server info: still answer the basics
            LOGGER.warning("could not list monitors: %s", exc)
            monitors = []
        return {"width": width, "height": height, "cursor_x": cursor_x, "cursor_y": cursor_y,
                "monitors": monitors, "input_backend": input_backend_name()}

    return _tracked("get_screen_info", {}, run)


def _image_result(image: Any, x: int, y: int, scale: float, method: str, grid: bool) -> list[Any]:
    jpeg, caption = imaging.render(image, x, y, scale, method, grid)
    return [McpImage(data=jpeg, format="jpeg"), caption]


@mcp.tool()
def take_screenshot(resize_factor: float = 0.5, show_grid: bool = False, monitor_index: int = 0) -> Any:
    """Capture the screen and return it as an image plus a coordinates note (never saved to disk).

    resize_factor: 0.1 to 1.0. Smaller = fewer tokens. 0.5 halves width and height.
    show_grid: draw a light numbered grid whose labels are REAL screen coordinates —
      use it before clicking small targets; it makes clicks far more precise.
    monitor_index: 0 = all monitors, 1..N = one monitor (see get_screen_info).
    Without the grid: screen pixel = origin + image pixel / resize_factor (the note says it).
    """

    def run() -> Any:
        factor = _clamp(resize_factor, MIN_RESIZE, MAX_RESIZE, "resize_factor")
        image, method, box = grab_monitor(monitor_index)
        small = imaging.resize(image, factor)
        return _image_result(small, box["left"], box["top"], factor, method, show_grid)

    params = {"resize_factor": resize_factor, "show_grid": show_grid, "monitor_index": monitor_index}
    return _tracked("take_screenshot", params, run)


@mcp.tool()
def crop_screenshot(
    x: int, y: int, width: int, height: int, zoom: float = 1.0, show_grid: bool = False
) -> Any:
    """Capture ONE region of the screen at full resolution (or zoomed) to read small text/icons.

    x, y = top-left corner of the region in screen pixels; width, height = its size (min 8).
    zoom: 1.0 = native pixels, up to 4.0 to enlarge tiny text. show_grid labels screen coordinates.
    Use it when a resized take_screenshot is too blurry to read a label or hit a small icon.
    """

    def run() -> Any:
        scale = _clamp(zoom, 1.0, MAX_ZOOM, "zoom")
        if width < MIN_CROP or height < MIN_CROP:
            raise ValueError(f"width and height must be at least {MIN_CROP} pixels")
        image, method, box = grab_monitor(0)
        left, top = x - box["left"], y - box["top"]
        if left < 0 or top < 0 or left + width > image.width or top + height > image.height:
            raise ValueError(
                f"Region ({x}, {y}, {width}x{height}) leaves the screen "
                f"({box['left']}, {box['top']}, {image.width}x{image.height})"
            )
        region = imaging.resize(image.crop((left, top, left + width, top + height)), scale)
        return _image_result(region, x, y, scale, method, show_grid)

    params = {"x": x, "y": y, "width": width, "height": height, "zoom": zoom, "show_grid": show_grid}
    return _tracked("crop_screenshot", params, run)


@mcp.tool()
def get_active_window() -> dict[str, Any]:
    """Title and rectangle (x, y, width, height) of the window currently in focus.

    Check it before clicking or typing: if a pop-up or another app took the focus,
    the title tells you, and you avoid acting on the wrong window.
    Returns {"ok": false, ...} when the desktop does not expose this (e.g. GNOME Wayland).
    """

    def run() -> dict[str, Any]:
        info = active_window()
        if info is None:
            warning = "Could not read the active window on this desktop; use a screenshot."
            return {"ok": False, "warning": warning}
        return {"ok": True, **info}

    return _tracked("get_active_window", {}, run)


@mcp.tool()
def move_mouse(x: int, y: int, duration: float = 0.2) -> dict[str, Any]:
    """Move the cursor smoothly to screen pixel (x, y) in ``duration`` seconds (0-5)."""

    def run() -> dict[str, Any]:
        validate_point(x, y)
        gui().moveTo(x, y, duration=_clamp(duration, 0.0, MAX_DURATION, "duration"))
        return _with_cursor_check({"ok": True, "x": x, "y": y}, x, y)

    return _tracked("move_mouse", {"x": x, "y": y, "duration": duration}, run)


@mcp.tool()
def click_at(x: int, y: int, button: Button = "left", clicks: int = 1) -> dict[str, Any]:
    """Move to screen pixel (x, y) and click. button: left|right|middle. clicks: 1-3 (2 = double-click)."""

    def run() -> dict[str, Any]:
        validate_point(x, y)
        count = int(_clamp(clicks, 1, MAX_CLICKS, "clicks"))
        gui().click(x=x, y=y, button=button, clicks=count, interval=0.1)
        return _with_cursor_check({"ok": True, "x": x, "y": y, "button": button, "clicks": count}, x, y)

    return _tracked("click_at", {"x": x, "y": y, "button": button, "clicks": clicks}, run)


@mcp.tool()
def drag_mouse(
    start_x: int, start_y: int, end_x: int, end_y: int, duration: float = 0.5
) -> dict[str, Any]:
    """Press the left button at (start_x, start_y), drag to (end_x, end_y) and release.

    Use it to move windows, select text, draw or drag files. duration: 0-5 seconds.
    """

    def run() -> dict[str, Any]:
        validate_point(start_x, start_y)
        validate_point(end_x, end_y)
        seconds = _clamp(duration, 0.0, MAX_DURATION, "duration")
        gui().moveTo(start_x, start_y)
        gui().dragTo(end_x, end_y, duration=seconds, button="left")
        return {"ok": True, "from": [start_x, start_y], "to": [end_x, end_y]}

    params = {"start_x": start_x, "start_y": start_y, "end_x": end_x, "end_y": end_y, "duration": duration}
    return _tracked("drag_mouse", params, run)


@mcp.tool()
def scroll_screen(clicks: int, x: int | None = None, y: int | None = None) -> dict[str, Any]:
    """Scroll the mouse wheel. Positive ``clicks`` = up, negative = down (-100 to 100).

    If x and y are given the cursor moves there first (scrolls the panel under it).
    """

    def run() -> dict[str, Any]:
        amount = int(_clamp(clicks, -MAX_SCROLL, MAX_SCROLL, "clicks"))
        if (x is None) != (y is None):
            raise ValueError("Give both x and y, or neither")
        if x is not None and y is not None:
            validate_point(x, y)
            gui().scroll(amount, x=x, y=y)
        else:
            gui().scroll(amount)
        return {"ok": True, "clicks": amount}

    return _tracked("scroll_screen", {"clicks": clicks, "x": x, "y": y}, run)


@mcp.tool()
def type_text(text: str, interval: float = 0.02) -> dict[str, Any]:
    """Type ``text`` into the focused window, one key every ``interval`` seconds (0-1).

    Click the target field first. Max 5000 characters. The text is NOT logged:
    the local log stores only <REDACTED_TEXT: length=N>. pyautogui types ASCII
    reliably; for accented or non-Latin text paste it via the clipboard instead.
    """

    def run() -> dict[str, Any]:
        if not text:
            raise ValueError("text is empty")
        if len(text) > MAX_TEXT:
            raise ValueError(f"text is longer than {MAX_TEXT} characters")
        gui().write(text, interval=_clamp(interval, 0.0, MAX_INTERVAL, "interval"))
        return {"ok": True, "typed_length": len(text)}

    return _tracked("type_text", {"text": text, "interval": interval}, run)


@mcp.tool()
def press_key(keys: list[str]) -> dict[str, Any]:
    """Press one key or a shortcut (keys pressed together, released in reverse order).

    Examples: ["enter"], ["ctrl", "c"], ["ctrl", "shift", "t"], ["alt", "tab"], ["f5"].
    Names follow pyautogui (enter, esc, tab, space, backspace, up, down, win, command...).
    """

    def run() -> dict[str, Any]:
        normalized = validate_keys(keys)
        if len(normalized) == 1:
            gui().press(normalized[0])
        else:
            gui().hotkey(*normalized)
        return {"ok": True, "keys": normalized}

    return _tracked("press_key", {"keys": keys}, run)


@mcp.tool()
def paste_text(text: str) -> dict[str, Any]:
    """Insert text instantly by copying it to the clipboard and pressing Ctrl+V (Command+V on macOS).

    Prefer this over type_text for long text and for accents/emoji (ç, ã, é, 你好, 🙂).
    Click the target field first. The text is NOT logged (<REDACTED_TEXT: length=N>).
    Note: the text stays on the clipboard afterwards.
    """

    def run() -> dict[str, Any]:
        if not text:
            raise ValueError("text is empty")
        if len(text) > MAX_PASTE:
            raise ValueError(f"text is longer than {MAX_PASTE} characters")
        backend = clipboard.set_text(text)
        gui().hotkey("command" if sys.platform == "darwin" else "ctrl", "v")
        return {"ok": True, "pasted_length": len(text), "clipboard": backend}

    return _tracked("paste_text", {"text": text}, run)


@mcp.tool()
def wait_seconds(seconds: float) -> dict[str, Any]:
    """Wait (0 to 30 s) for a page, program or animation to load before the next screenshot."""

    def run() -> dict[str, Any]:
        time.sleep(_clamp(seconds, 0.0, MAX_WAIT, "seconds"))
        return {"ok": True, "waited": seconds}

    return _tracked("wait_seconds", {"seconds": seconds}, run)


@mcp.tool()
def record_skill_lesson(
    task_summary: str, action_sequence: list[str], success: bool, notes: str = ""
) -> dict[str, Any]:
    """Save what you learned from a finished task so Tony improves over time.

    Write it ABSTRACT and ANONYMOUS: "Open the browser and search the web",
    never names, e-mails, passwords, file contents or the literal text typed.
    task_summary: one sentence (3-500 chars).
    action_sequence: the steps that worked, in order, e.g.
      ["press_key ['super']", "type_text <app name>", "press_key ['enter']",
       "take_screenshot to confirm the window opened"].
    success: did the task finish correctly? notes: tips/pitfalls (optional).
    Saved locally to trajectories/tony_lessons.jsonl (e-mails, URLs, tokens,
    long numbers and home paths are masked automatically). Nothing is uploaded.
    """

    def run() -> dict[str, Any]:
        lesson = STORE.record_lesson(task_summary, action_sequence, success, notes)
        return {"ok": True, "saved_to": str(STORE.lessons_path), "lesson": lesson.model_dump()}

    params = {"task_summary": task_summary, "steps": len(action_sequence), "success": success}
    return _tracked("record_skill_lesson", params, run)


@mcp.tool()
def list_skill_lessons(limit: int = 10) -> dict[str, Any]:
    """Read the most recent lessons (max 50) — check them before a task to reuse what worked."""

    def run() -> dict[str, Any]:
        count = int(_clamp(limit, 1, 50, "limit"))
        return {"ok": True, "lessons": STORE.read_lessons(count)}

    return _tracked("list_skill_lessons", {"limit": limit}, run)


@mcp.tool()
def recall_lessons(query: str, limit: int = 5) -> dict[str, Any]:
    """Search past lessons for a similar task and bring back the steps that WORKED.

    Call this at the START of a task, e.g. recall_lessons("abrir o terminal") or
    recall_lessons("open browser and search"). Matching is by keywords (accents and
    case ignored); best match first, with a ``score``. Reuse the ``action_sequence``,
    but still verify each step with a screenshot — the screen may differ.
    """

    def run() -> dict[str, Any]:
        count = int(_clamp(limit, 1, 20, "limit"))
        found = STORE.recall(query, count)
        return {"ok": True, "query": query, "found": len(found), "lessons": found}

    return _tracked("recall_lessons", {"query": query, "limit": limit}, run)


# Extra tools living in their own modules (they register on ``mcp`` when imported).
from tony_mcp.tools_batch import do_steps  # noqa: E402, F401
from tony_mcp.tools_learning import suggest_lesson  # noqa: E402, F401
from tony_mcp.tools_system import run_terminal_command  # noqa: E402, F401
from tony_mcp.tools_text import click_text, find_text, list_elements, wait_for_text  # noqa: E402, F401


def main() -> None:
    """Entry point: start the stdio MCP server."""
    LOGGER.info("Tony Vision & Action %s — logs in %s", __version__, STORE.directory)
    mcp.run()


if __name__ == "__main__":
    main()
