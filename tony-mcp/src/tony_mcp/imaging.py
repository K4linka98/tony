"""Image helpers for Tony Vision: coordinate grid overlay, resize and JPEG encoding.

The grid labels show REAL SCREEN coordinates (not image pixels), so the AI can
read a position straight off the picture and pass it to ``click_at`` without
any conversion, even when the screenshot was resized, cropped or zoomed.
"""

from __future__ import annotations

import io
import json
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

JPEG_QUALITY = 80
GRID_STEPS = (10, 25, 50, 100, 200, 250, 500)  # screen-pixel spacings to choose from
TARGET_CELLS = 12  # aim for about this many grid columns across the image
LINE_RGBA = (255, 0, 160, 90)
MAJOR_RGBA = (255, 0, 160, 160)
LABEL_RGBA = (255, 255, 255, 255)
LABEL_BG_RGBA = (0, 0, 0, 170)
FONT_SIZE = 13


@lru_cache(maxsize=1)
def _font() -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=FONT_SIZE)  # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


def grid_step(screen_span: int) -> int:
    """Pick a round spacing (in screen pixels) giving roughly TARGET_CELLS columns."""
    wanted = screen_span / TARGET_CELLS
    return min(GRID_STEPS, key=lambda step: abs(step - wanted))


def _grid_positions(origin: int, length_px: int, scale: float, step: int) -> list[tuple[int, int]]:
    """(screen value, image pixel) for every multiple of ``step`` inside the image."""
    first = -(-origin // step) * step  # ceil to the next multiple
    last = origin + int(length_px / scale)
    return [(value, round((value - origin) * scale)) for value in range(first, last + 1, step)]


def _label(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str) -> None:
    font = _font()
    left, top, right, bottom = draw.textbbox(xy, text, font=font)
    draw.rectangle((left - 1, top - 1, right + 1, bottom + 1), fill=LABEL_BG_RGBA)
    draw.text(xy, text, fill=LABEL_RGBA, font=font)


def draw_grid(image: Image.Image, origin_x: int, origin_y: int, scale: float) -> Image.Image:
    """Return a NEW image with a translucent grid labelled in screen coordinates.

    origin_x/origin_y: screen position of the image's top-left pixel.
    scale: image pixels per screen pixel (the resize_factor or zoom used).
    """
    base = image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    step = grid_step(int(base.width / scale))

    for value, px in _grid_positions(origin_x, base.width, scale, step):
        color = MAJOR_RGBA if value % (step * 2) == 0 else LINE_RGBA
        draw.line([(px, 0), (px, base.height)], fill=color, width=1)
        _label(draw, (px + 2, 2), str(value))
    for value, py in _grid_positions(origin_y, base.height, scale, step):
        color = MAJOR_RGBA if value % (step * 2) == 0 else LINE_RGBA
        draw.line([(0, py), (base.width, py)], fill=color, width=1)
        _label(draw, (2, py + 2), str(value))
    return Image.alpha_composite(base, overlay).convert("RGB")


def resize(image: Image.Image, factor: float) -> Image.Image:
    """Return a resized copy (factor < 1 shrinks, > 1 zooms in)."""
    if factor == 1.0:
        return image
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    return image.resize(size, Image.Resampling.LANCZOS)


def to_jpeg(image: Image.Image) -> bytes:
    """Encode in memory (never touches the disk)."""
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


def caption(origin_x: int, origin_y: int, scale: float, method: str, grid: bool) -> str:
    """Text sent next to every image: how to turn image pixels into screen pixels."""
    rule = (
        "Grid labels are SCREEN coordinates: read them and click directly."
        if grid
        else f"screen_x = {origin_x} + image_x / {scale:g}; screen_y = {origin_y} + image_y / {scale:g}"
    )
    note = {"origin": [origin_x, origin_y], "scale": scale, "capture": method, "coordinates": rule}
    return json.dumps(note)


def render(image: Image.Image, x: int, y: int, scale: float, method: str, grid: bool) -> tuple[bytes, str]:
    """JPEG bytes (grid drawn if asked) + the coordinates caption sent next to it."""
    if grid:
        image = draw_grid(image, x, y, scale)
    return to_jpeg(image), caption(x, y, scale, method, grid)
