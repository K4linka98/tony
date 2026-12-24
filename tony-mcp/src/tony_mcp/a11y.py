"""Clickable elements from the OS accessibility tree (buttons, links, fields) with exact boxes.

- Linux: AT-SPI (needs accessibility enabled in the desktop session). PyGObject is a system
  package that is often missing from virtualenvs, so when ``gi`` cannot be imported here this
  module re-runs itself with the system Python (``/usr/bin/python3 -I a11y.py``) and reads JSON.
- Windows: UI Automation via the optional ``uiautomation`` package (foreground window).
- Elsewhere: not available; callers fall back to OCR (find_text) or screenshots.

Element = {"name", "role", "box": [x, y, w, h], "x", "y"} in screen pixels (x, y = center).

Wayland note: apps there do not know where their window sits, so AT-SPI "screen" boxes are
really relative to the window's client area. When that happens (the focused window reports
origin 0,0) the boxes are shifted by the compositor's window rectangle (``window.py``), minus
the title bar / borders, so ``click_at(x, y)`` lands on the element.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any

MAX_NODES = 4000
MAX_DEPTH = 40
WALK_SECONDS = 5.0
SYSTEM_PYTHON = "/usr/bin/python3"
NO_GI = "PyGObject (gi) is not installed: install python-gobject / python3-gi"
NO_ATSPI = "AT-SPI is not available: install python-gobject and at-spi2-core"
CLICKABLE_ROLES = frozenset({
    "push button", "toggle button", "check box", "radio button", "menu item", "link", "entry",
    "text", "combo box", "page tab", "list item", "password text", "spin button", "slider",
    "check menu item", "radio menu item", "tree item",
})
DISABLED_HINT = (
    "The accessibility tree is empty. On Linux enable it (KDE: System Settings > Accessibility, or "
    "`gsettings set org.gnome.desktop.interface toolkit-accessibility true`) and reopen the app; "
    "meanwhile use find_text or take_screenshot."
)


class A11yUnavailable(RuntimeError):
    """No accessibility backend on this system."""


def element(name: str, role: str, x: int, y: int, width: int, height: int) -> dict[str, Any]:
    return {"name": name, "role": role, "box": [x, y, width, height],
            "x": x + width // 2, "y": y + height // 2}


def filter_elements(items: list[dict[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    """Keep elements whose name contains ``query`` (case-insensitive); exact names first."""
    wanted = query.strip().lower()
    if wanted:
        items = [item for item in items if wanted in item["name"].lower()]
        items = sorted(items, key=lambda item: (item["name"].lower() != wanted, len(item["name"])))
    return items[:limit]


# ---------------------------------------------------------------- Linux (AT-SPI)
def to_screen(items: list[dict[str, Any]], client: list[int], frame: dict[str, Any]) -> list[dict[str, Any]]:
    """Shift window-relative boxes to screen pixels (Wayland). Returns new elements.

    ``client`` = [x, y, w, h] of the window as AT-SPI sees it (origin 0,0 on Wayland);
    ``frame`` = compositor rectangle {"x", "y", "width", "height"} including decorations.
    Side and bottom borders are assumed equal; the rest of the height is the title bar.
    """
    border = max(0, (frame["width"] - client[2]) // 2)
    left = frame["x"] + border
    top = frame["y"] + max(0, frame["height"] - client[3] - border)
    return [element(item["name"], item["role"], item["box"][0] + left, item["box"][1] + top,
                    item["box"][2], item["box"][3]) for item in items]


def _is_wayland() -> bool:
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def _fix_wayland(walk: dict[str, Any]) -> list[dict[str, Any]]:
    items, client = walk["elements"], walk.get("window")
    if not (_is_wayland() and client and client[0] == 0 and client[1] == 0):
        return items
    from tony_mcp import window  # local import: keeps the system-Python helper mode light

    frame = window.active_window() or {}
    if not all(key in frame for key in ("x", "y", "width", "height")):
        return items
    return to_screen(items, client, frame)


def _walk_atspi() -> dict[str, Any]:
    """Walk the focused window: {"elements": [...], "window": [x, y, w, h] of it, or None}."""
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    found: list[dict[str, Any]] = []
    budget = {"nodes": 0}
    deadline = time.monotonic() + WALK_SECONDS

    def walk(node: Any, depth: int) -> None:
        if budget["nodes"] >= MAX_NODES or depth > MAX_DEPTH or time.monotonic() > deadline:
            return
        budget["nodes"] += 1
        try:
            role = node.get_role_name()
            if role in CLICKABLE_ROLES and node.get_state_set().contains(Atspi.StateType.SHOWING):
                box = node.get_extents(Atspi.CoordType.SCREEN)
                if box.width > 0 and box.height > 0:
                    found.append(element(node.get_name() or "", role, box.x, box.y, box.width, box.height))
            for index in range(node.get_child_count()):
                walk(node.get_child_at_index(index), depth + 1)
        except Exception:  # noqa: BLE001 - apps vanish mid-walk; skip that branch
            return

    desktop = Atspi.get_desktop(0)
    apps = [desktop.get_child_at_index(i) for i in range(desktop.get_child_count())]
    active = [win for app in apps for win in _children(app)
              if win.get_state_set().contains(Atspi.StateType.ACTIVE)]
    for root in active or apps:  # the focused window first; everything if none reports focus
        walk(root, 0)
    return {"elements": found, "window": _extents(active[0], Atspi) if len(active) == 1 else None}


def _extents(node: Any, atspi: Any) -> list[int] | None:
    try:
        box = node.get_extents(atspi.CoordType.SCREEN)
    except Exception:  # noqa: BLE001
        return None
    return [box.x, box.y, box.width, box.height]


def _children(node: Any) -> list[Any]:
    try:
        return [node.get_child_at_index(i) for i in range(node.get_child_count())]
    except Exception:  # noqa: BLE001
        return []


def _linux_elements() -> list[dict[str, Any]]:
    try:
        import gi  # noqa: F401
    except ImportError:
        if not os.path.exists(SYSTEM_PYTHON) or sys.executable == SYSTEM_PYTHON:
            raise A11yUnavailable(NO_GI) from None
        done = subprocess.run([SYSTEM_PYTHON, "-I", __file__], capture_output=True, text=True,
                              timeout=WALK_SECONDS + 10)
        if done.returncode != 0:
            raise A11yUnavailable(NO_ATSPI) from None
        return _fix_wayland(json.loads(done.stdout))
    return _fix_wayland(_walk_atspi())


# ---------------------------------------------------------------- Windows (UI Automation)
def _windows_elements() -> list[dict[str, Any]]:
    try:
        import uiautomation as auto
    except ImportError as exc:
        raise A11yUnavailable("pip install uiautomation to list elements on Windows") from exc
    found: list[dict[str, Any]] = []
    root = auto.GetForegroundControl()
    for control, _depth in auto.WalkControl(root, maxDepth=MAX_DEPTH):
        if len(found) >= MAX_NODES:
            break
        rect = control.BoundingRectangle
        if control.IsKeyboardFocusable and rect.width() > 0 and rect.height() > 0:
            role = control.ControlTypeName.replace("Control", "").lower()
            found.append(element(control.Name or "", role, rect.left, rect.top, rect.width(), rect.height()))
    return found


def list_elements() -> list[dict[str, Any]]:
    if sys.platform.startswith("linux"):
        return _linux_elements()
    if sys.platform == "win32":
        return _windows_elements()
    raise A11yUnavailable(f"accessibility listing is not supported on {sys.platform} yet")


if __name__ == "__main__":  # helper mode: run by the system Python, prints JSON
    json.dump(_walk_atspi(), sys.stdout)
