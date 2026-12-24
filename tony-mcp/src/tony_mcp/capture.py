"""Screen capture for Tony Vision: mss first, native tools as a fallback.

On X11, Windows and macOS ``mss`` grabs the screen directly in memory.
On Wayland, ``mss`` reads the X11 compatibility layer (XWayland), which comes
back fully BLACK. When that happens we fall back to the desktop's own
screenshot tool (grim, spectacle, gnome-screenshot, scrot), writing to a
private temporary file that is deleted right after it is loaded.
Nothing is ever kept on disk.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image

LOGGER = logging.getLogger("tony_mcp.capture")

TOOL_TIMEOUT_SECONDS = 15

# Each entry: executable name, argument list where "{out}" is the output file.
FALLBACK_TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("grim", ("{out}",)),
    ("spectacle", ("-b", "-n", "-f", "-o", "{out}")),
    ("gnome-screenshot", ("-f", "{out}")),
    ("scrot", ("-o", "{out}")),
)


class CaptureError(RuntimeError):
    """No capture method produced a usable image."""


def is_blank(image: Image.Image) -> bool:
    """True when every pixel is black (the classic Wayland/XWayland symptom)."""
    extrema = image.convert("L").getextrema()
    return extrema == (0, 0)


def _grab_mss() -> Image.Image:
    import mss  # imported lazily: keeps module import cheap and testable

    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as sct:
        monitor = sct.monitors[0]  # 0 = all monitors combined
        shot = sct.grab(monitor)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def _grab_with_tool(name: str, args: tuple[str, ...]) -> Image.Image | None:
    executable = shutil.which(name)
    if not executable:
        return None
    with tempfile.TemporaryDirectory(prefix="tony-mcp-") as tmp:
        out = Path(tmp) / "screen.png"
        command = [executable, *(arg.replace("{out}", str(out)) for arg in args)]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=TOOL_TIMEOUT_SECONDS)
        except (subprocess.SubprocessError, OSError) as exc:
            LOGGER.warning("capture with %s failed: %s", name, exc)
            return None
        if not out.is_file():
            return None
        with Image.open(out) as img:
            return img.convert("RGB")  # load into memory before the temp dir is deleted


def list_monitors() -> list[dict[str, int]]:
    """Monitor rectangles from mss: index 0 = all monitors combined, 1..N = each monitor.

    mss reads the layout even on Wayland (only its pixels come back black).
    """
    import mss

    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as sct:
        return [
            {key: int(mon[key]) for key in ("left", "top", "width", "height")} for mon in sct.monitors
        ]


def monitor_box(monitor_index: int) -> dict[str, int]:
    """Rectangle of one monitor (0 = all). Raises ValueError for an unknown index."""
    monitors = list_monitors()
    if not 0 <= monitor_index < len(monitors):
        raise ValueError(f"monitor_index must be 0..{len(monitors) - 1} (0 = all monitors)")
    return monitors[monitor_index]


def grab_monitor(monitor_index: int = 0) -> tuple[Image.Image, str, dict[str, int]]:
    """Capture one monitor (0 = all). Returns (image, method, box in screen coordinates)."""
    box = monitor_box(monitor_index)
    image, method = grab_screen()
    if monitor_index == 0:
        return image, method, box
    everything = list_monitors()[0]
    left, top = box["left"] - everything["left"], box["top"] - everything["top"]
    return image.crop((left, top, left + box["width"], top + box["height"])), method, box


# Screenshot tools (spectacle above all) fail when two captures run at the same time,
# e.g. wait_for_text polling while another tool captures. Captures take turns.
_CAPTURE_LOCK = threading.Lock()


def grab_screen() -> tuple[Image.Image, str]:
    """Return (RGB image of the whole screen, method used). Raises CaptureError."""
    with _CAPTURE_LOCK:
        return _grab_screen_unlocked()


def _grab_screen_unlocked() -> tuple[Image.Image, str]:
    try:
        image = _grab_mss()
        if not is_blank(image):
            return image, "mss"
        LOGGER.info("mss returned a black frame (Wayland?); trying native tools")
    except Exception as exc:  # mss raises several platform-specific types
        LOGGER.warning("mss capture failed: %s", exc)

    for name, args in FALLBACK_TOOLS:
        image = _grab_with_tool(name, args)
        if image is not None and not is_blank(image):
            return image, name
    raise CaptureError(
        "Could not capture the screen. On Wayland install 'grim' (wlroots) or use KDE "
        "'spectacle' / GNOME 'gnome-screenshot'; a locked or sleeping screen is always black."
    )
