"""Clipboard writing for ``paste_text``: pyperclip first, native tools as fallback.

Pasting is instant and keeps accents/emoji intact (ç, ã, é...), unlike typing
key by key. On Linux, pyperclip needs wl-clipboard or xclip/xsel; when none is
installed we try KDE's clipboard manager (klipper) over D-Bus.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

LOGGER = logging.getLogger("tony_mcp.clipboard")
TIMEOUT_SECONDS = 5


class ClipboardError(RuntimeError):
    """No clipboard backend accepted the text."""


def _pyperclip(text: str) -> bool:
    try:
        import pyperclip

        pyperclip.copy(text)
        return True
    except Exception as exc:  # PyperclipException when no backend exists
        LOGGER.debug("pyperclip failed: %s", exc)
        return False


def _native_commands(text: str) -> list[tuple[list[str], str | None]]:
    """(command, stdin) pairs; text goes through stdin whenever the tool allows it."""
    commands: list[tuple[list[str], str | None]] = [
        (["wl-copy"], text),
        (["xclip", "-selection", "clipboard"], text),
        (["xsel", "--clipboard", "--input"], text),
    ]
    qdbus = shutil.which("qdbus6") or shutil.which("qdbus-qt6") or shutil.which("qdbus")
    if qdbus:
        commands.append(([qdbus, "org.kde.klipper", "/klipper", "setClipboardContents", text], None))
    return commands


def set_text(text: str) -> str:
    """Put ``text`` on the clipboard. Returns the backend used; raises ClipboardError."""
    if _pyperclip(text):
        return "pyperclip"
    for command, stdin in _native_commands(text):
        if not shutil.which(command[0]):
            continue
        try:
            subprocess.run(
                command, input=stdin, text=True, capture_output=True, timeout=TIMEOUT_SECONDS, check=True
            )
        except (subprocess.SubprocessError, OSError) as exc:
            LOGGER.debug("%s failed: %s", command[0], exc)
            continue
        return command[0].rsplit("/", 1)[-1]
    raise ClipboardError(
        "No clipboard available. Install wl-clipboard (Wayland) or xclip (X11)."
    )
