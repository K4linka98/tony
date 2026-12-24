"""Find text on the screen with OCR (Tesseract) and return where it is, in screen pixels.

Lets the AI say "click 'Save'" instead of estimating coordinates from a picture.
Needs the ``tesseract`` program and the ``pytesseract`` package (``pip install tony-mcp[ocr]``).
Matching ignores case and accents, and prefers the tightest match (a button label
rather than a long paragraph that happens to contain the word).
"""

from __future__ import annotations

import os
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from PIL import Image

MIN_CONFIDENCE = 30  # tesseract word confidence (0-100); below this is noise
PREFERRED_LANGS = ("por", "eng")
BAND_OVERLAP = 48  # px shared by neighbour bands so a text line cut at the border is read whole
MIN_BAND_HEIGHT = 150
MAX_BANDS = 8


class OcrUnavailable(RuntimeError):
    """pytesseract or the tesseract program is missing."""


@dataclass(frozen=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float
    line_key: tuple[int, ...]


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def _tesseract() -> Any:
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
    except Exception as exc:  # ImportError or TesseractNotFoundError
        raise OcrUnavailable(
            "OCR needs Tesseract: install the 'tesseract' program (plus a language pack such as "
            "'tesseract-data-por') and run: pip install pytesseract"
        ) from exc
    return pytesseract


def languages(tess: Any) -> str:
    available = set(tess.get_languages(config=""))
    chosen = [lang for lang in PREFERRED_LANGS if lang in available]
    return "+".join(chosen) or "eng"


def band_count(height: int) -> int:
    """How many horizontal bands to OCR in parallel (Tesseract uses ~1 core per image)."""
    cores = max(1, (os.cpu_count() or 2) // 2)
    return max(1, min(MAX_BANDS, cores, height // MIN_BAND_HEIGHT))


def _read_band(tess: Any, image: Image.Image, lang: str, band: int, top: int) -> list[Word]:
    data = tess.image_to_data(image, lang=lang, output_type=tess.Output.DICT)
    words = []
    for i, raw in enumerate(data["text"]):
        text = str(raw).strip()
        if not text or float(data["conf"][i]) < MIN_CONFIDENCE:
            continue
        key = (band, int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        words.append(Word(text, int(data["left"][i]), top + int(data["top"][i]),
                          int(data["width"][i]), int(data["height"][i]), float(data["conf"][i]), key))
    return words


def read_words(image: Image.Image, bands: int | None = None) -> list[Word]:
    """Every confident word with its box (image pixels).

    The image is cut into horizontal bands read in parallel (about 2x-4x faster on big
    screens). Bands overlap so no line is lost at a border; each word is kept only by the
    band whose own (non-overlapping) slice contains the word's center, so nothing repeats.
    """
    tess = _tesseract()
    lang = languages(tess)
    count = bands or band_count(image.height)
    if count <= 1:
        return _read_band(tess, image, lang, 0, 0)
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # one thread per tesseract process
    step = -(-image.height // count)  # ceiling division
    jobs = []
    for band in range(count):
        core_top, core_bottom = band * step, min(image.height, (band + 1) * step)
        top, bottom = max(0, core_top - BAND_OVERLAP), min(image.height, core_bottom + BAND_OVERLAP)
        jobs.append((band, top, core_top, core_bottom, image.crop((0, top, image.width, bottom))))
    with ThreadPoolExecutor(max_workers=count) as pool:
        results = list(pool.map(lambda job: _read_band(tess, job[4], lang, job[0], job[1]), jobs))
    words = []
    for (_band, _top, core_top, core_bottom, _crop), found in zip(jobs, results, strict=True):
        words.extend(w for w in found if core_top <= w.top + w.height // 2 < core_bottom)
    return words


def group_lines(words: list[Word]) -> list[list[Word]]:
    lines: dict[tuple[int, int, int], list[Word]] = {}
    for word in words:
        lines.setdefault(word.line_key, []).append(word)
    return [sorted(line, key=lambda w: w.left) for line in lines.values()]


def _span_box(span: list[Word]) -> tuple[int, int, int, int]:
    left = min(w.left for w in span)
    top = min(w.top for w in span)
    right = max(w.left + w.width for w in span)
    bottom = max(w.top + w.height for w in span)
    return left, top, right - left, bottom - top


def find_in_lines(query: str, lines: list[list[Word]]) -> list[dict[str, Any]]:
    """Matches of ``query`` (smallest word span per line), tightest first. Coordinates in image pixels."""
    target = fold(query)
    if not target:
        return []
    matches = []
    for line in lines:
        best: list[Word] | None = None
        for start in range(len(line)):
            for end in range(start, len(line)):
                span = line[start : end + 1]
                if target in fold(" ".join(w.text for w in span)):
                    if best is None or len(span) < len(best):
                        best = span
                    break
        if best is None:
            continue
        left, top, width, height = _span_box(best)
        line_text = " ".join(w.text for w in line)
        matches.append({
            "text": " ".join(w.text for w in best),
            "line": line_text,
            "box": [left, top, width, height],
            "confidence": round(sum(w.conf for w in best) / len(best)),
            "_extra": len(fold(line_text)) - len(target),
        })
    matches.sort(key=lambda m: (m["_extra"], -m["confidence"]))
    return [{k: v for k, v in m.items() if k != "_extra"} for m in matches]


def to_screen(match: dict[str, Any], origin_x: int, origin_y: int, scale: float) -> dict[str, Any]:
    """Return a NEW match with box and center converted to screen pixels."""
    left, top, width, height = match["box"]
    box = [
        origin_x + round(left / scale),
        origin_y + round(top / scale),
        round(width / scale),
        round(height / scale),
    ]
    center = [box[0] + box[2] // 2, box[1] + box[3] // 2]
    return {**match, "box": box, "x": center[0], "y": center[1]}
