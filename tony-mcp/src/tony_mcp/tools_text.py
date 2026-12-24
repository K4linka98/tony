"""Text tools for Tony: find text on the screen (OCR) and click it by its label.

Registered on the same MCP server (imported at the end of ``server.py``), kept in
their own file so ``server.py`` stays small.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

from PIL import Image

from tony_mcp import a11y, imaging, ocr
from tony_mcp import server as srv
from tony_mcp.capture import grab_monitor

MAX_MATCHES = 10
FAST_SCALE = 1.0  # first pass: normal size (fast)
SHARP_SCALE = 2.0  # second pass only when the first finds nothing: small fonts read better enlarged
WAIT_POLL_SECONDS = 0.5
REGION_SIZE = 4  # [x, y, width, height]

# Last OCR result: the same screen image is never read twice (e.g. find_text then click_text).
_CACHE: dict[str, Any] = {"key": None, "lines": None}


def _crop(image: Image.Image, box: dict[str, int], region: list[int] | None) -> tuple[Image.Image, int, int]:
    """Cut ``region`` [x, y, w, h] (screen coords) out of the capture. Returns (image, origin_x, origin_y)."""
    if not region:
        return image, box["left"], box["top"]
    if len(region) != REGION_SIZE or region[2] <= 0 or region[3] <= 0:
        raise ValueError("region must be [x, y, width, height] with positive width and height")
    x, y, width, height = (int(v) for v in region)
    left, top = max(0, x - box["left"]), max(0, y - box["top"])
    right, bottom = min(image.width, left + width), min(image.height, top + height)
    if right <= left or bottom <= top:
        raise ValueError("region is outside the screen")
    return image.crop((left, top, right, bottom)), box["left"] + left, box["top"] + top


def _lines(image: Image.Image, scale: float) -> list[list[ocr.Word]]:
    key = hashlib.blake2b(image.tobytes(), digest_size=16).hexdigest() + f"@{scale}@{image.size}"
    if _CACHE["key"] != key:
        _CACHE["lines"] = ocr.group_lines(ocr.read_words(imaging.resize(image, scale)))
        _CACHE["key"] = key
    return _CACHE["lines"]


def _matches(text: str, monitor_index: int, region: list[int] | None = None) -> list[dict[str, Any]]:
    if not text.strip():
        raise ValueError("text is empty")
    capture, _method, box = grab_monitor(monitor_index)
    image, origin_x, origin_y = _crop(capture, box, region)
    for scale in (FAST_SCALE, SHARP_SCALE):
        found = ocr.find_in_lines(text, _lines(image, scale))
        if found:
            return [ocr.to_screen(m, origin_x, origin_y, scale) for m in found[:MAX_MATCHES]]
    return []


@srv.mcp.tool()
def find_text(text: str, monitor_index: int = 0, region: list[int] | None = None) -> dict[str, Any]:
    """Find where ``text`` is written on the screen (OCR). Returns matches with screen x, y.

    Case and accents are ignored; the tightest match (a button label, not a paragraph)
    comes first. Each match: {"text", "line", "x", "y" (center), "box" [x, y, w, h], "confidence"}.
    region: optional [x, y, width, height] in screen pixels to read only part of the screen
    (much faster, e.g. the active window from get_active_window). Takes ~1-3 s for a full screen.
    Needs Tesseract installed. Text drawn as images or in stylized game fonts may not be read.
    """

    def run() -> dict[str, Any]:
        found = _matches(text, monitor_index, region)
        return {"ok": bool(found), "query": text, "found": len(found), "matches": found}

    params = {"text_query": text, "monitor_index": monitor_index, "region": region}
    return srv._tracked("find_text", params, run)


@srv.mcp.tool()
def wait_for_text(
    text: str, timeout: float = 10.0, region: list[int] | None = None, gone: bool = False
) -> dict[str, Any]:
    """Wait until ``text`` appears on the screen (or disappears, with gone=True), up to 30 s.

    Better than wait_seconds when you know what to expect ("Done", "Save", a dialog title):
    returns as soon as it shows up, with its position. ok=false after the timeout.
    region: optional [x, y, width, height] to watch only part of the screen (faster).
    """

    def run() -> dict[str, Any]:
        limit = srv._clamp(timeout, 0.0, srv.MAX_WAIT, "timeout")
        started = time.monotonic()
        while True:
            found = _matches(text, 0, region)
            waited = round(time.monotonic() - started, 1)
            if bool(found) != gone:
                return {"ok": True, "query": text, "gone": gone, "waited_seconds": waited,
                        "matches": found[:3]}
            if waited >= limit:
                state = "still on screen" if gone else "did not appear"
                return {"ok": False, "query": text, "waited_seconds": waited,
                        "hint": f"'{text}' {state} in {limit:.0f} s. Take a screenshot to see why."}
            time.sleep(WAIT_POLL_SECONDS)

    params = {"text_query": text, "timeout": timeout, "region": region, "gone": gone}
    return srv._tracked("wait_for_text", params, run)


@srv.mcp.tool()
def click_text(
    text: str, occurrence: int = 1, button: srv.Button = "left", clicks: int = 1,
    region: list[int] | None = None,
) -> dict[str, Any]:
    """Click the center of ``text`` found on the screen — no coordinates needed.

    occurrence: which match to click when the text appears more than once (1 = best match).
    region: optional [x, y, width, height] to search only part of the screen.
    If nothing is found, returns ok=false: take a screenshot, check the exact label
    (or its language), and try again or use click_at.
    """

    def run() -> dict[str, Any]:
        found = _matches(text, 0, region)
        if len(found) < occurrence or occurrence < 1:
            return {"ok": False, "query": text, "found": len(found),
                    "hint": "Text not found on screen. Take a screenshot and use the exact visible label."}
        target = found[occurrence - 1]
        srv.validate_point(target["x"], target["y"])
        count = int(srv._clamp(clicks, 1, srv.MAX_CLICKS, "clicks"))
        srv.gui().click(x=target["x"], y=target["y"], button=button, clicks=count, interval=0.1)
        result = {"ok": True, "query": text, "clicked": target, "found": len(found)}
        return srv._with_cursor_check(result, target["x"], target["y"])

    params = {"text_query": text, "occurrence": occurrence, "button": button, "clicks": clicks,
              "region": region}
    return srv._tracked("click_text", params, run)


MAX_ELEMENTS = 100


@srv.mcp.tool()
def list_elements(query: str = "", limit: int = 40) -> dict[str, Any]:
    """List clickable elements (buttons, links, fields, menu items) of the focused window.

    Read from the OS accessibility tree, so boxes are exact and need no OCR or screenshot.
    Each element: {"name", "role", "box" [x, y, w, h], "x", "y" (center)} -> click_at(x, y).
    query filters by name (case-insensitive). If the tree is empty (accessibility off, or a
    game/canvas app), use find_text or take_screenshot instead.
    """

    def run() -> dict[str, Any]:
        count = int(srv._clamp(limit, 1, MAX_ELEMENTS, "limit"))
        try:
            items = a11y.list_elements()
        except a11y.A11yUnavailable as exc:
            return {"ok": False, "error": str(exc), "hint": "Use find_text or take_screenshot."}
        found = a11y.filter_elements(items, query, count)
        if not items:
            return {"ok": False, "found": 0, "hint": a11y.DISABLED_HINT}
        return {"ok": bool(found), "found": len(found), "elements": found}

    return srv._tracked("list_elements", {"text_query": query, "limit": limit}, run)
