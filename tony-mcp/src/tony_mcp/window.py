"""Which window is in front? Title and rectangle of the focused window, on any OS.

Order of attempts:
* Windows / macOS -> ``pygetwindow`` (``getActiveWindow``)
* Linux KDE (X11 or Wayland) -> ``kdotool``
* Linux X11 -> ``xdotool``
* macOS fallback -> ``osascript`` (title only)

Returns ``None`` when no method works (e.g. GNOME Wayland, which hides other
windows from applications on purpose).
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from typing import Any

LOGGER = logging.getLogger("tony_mcp.window")
TIMEOUT_SECONDS = 5

_POSITION = re.compile(r"Position:\s*(-?\d+)\s*,\s*(-?\d+)")
_GEOMETRY = re.compile(r"Geometry:\s*(\d+)\s*x\s*(\d+)")


def _run(command: list[str]) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        LOGGER.debug("%s failed: %s", command[0], exc)
        return None
    return done.stdout.strip()


def _from_pygetwindow() -> dict[str, Any] | None:
    try:
        import pygetwindow
    except Exception:  # NotImplementedError on Linux, ImportError if missing
        return None
    try:
        win = pygetwindow.getActiveWindow()
    except Exception as exc:
        LOGGER.debug("pygetwindow failed: %s", exc)
        return None
    if win is None:
        return None
    title = win if isinstance(win, str) else win.title  # macOS returns just the title
    if isinstance(win, str):
        return {"title": title, "method": "pygetwindow"}
    return {
        "title": title,
        "x": win.left,
        "y": win.top,
        "width": win.width,
        "height": win.height,
        "method": "pygetwindow",
    }


def _from_dotool(tool: str) -> dict[str, Any] | None:
    if not shutil.which(tool):
        return None
    window_id = _run([tool, "getactivewindow"])
    if not window_id:
        return None
    window_id = window_id.split()[0]
    title = _run([tool, "getwindowname", window_id]) or ""
    geometry = _run([tool, "getwindowgeometry", window_id]) or ""
    info: dict[str, Any] = {"title": title, "method": tool}
    position, size = _POSITION.search(geometry), _GEOMETRY.search(geometry)
    if position and size:
        info.update(
            x=int(position.group(1)),
            y=int(position.group(2)),
            width=int(size.group(1)),
            height=int(size.group(2)),
        )
    return info


def _from_osascript() -> dict[str, Any] | None:
    script = 'tell application "System Events" to get name of first process whose frontmost is true'
    title = _run(["osascript", "-e", script]) if shutil.which("osascript") else None
    return {"title": title, "method": "osascript"} if title else None


def active_window() -> dict[str, Any] | None:
    """Title (and x, y, width, height when known) of the focused window, or None."""
    attempts = [_from_pygetwindow]
    if sys.platform.startswith("linux"):
        attempts = [lambda: _from_dotool("kdotool"), lambda: _from_dotool("xdotool")]
    elif sys.platform == "darwin":
        attempts.append(_from_osascript)
    for attempt in attempts:
        info = attempt()
        if info:
            return info
    return None
