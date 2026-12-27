"""Reads scanned pages with RapidOCR. It runs on this computer and needs no download at run time."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Protocol

from ..config import Settings
from ..errors import NotAvailable
from .model import OCR, PageText, Word


class OcrEngine(Protocol):
    def read(self, image) -> list[tuple[str, float, tuple[float, float, float, float]]]:
        """Return (text, confidence, (x0, top, x1, bottom)) in image pixels."""


def ocr_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("rapidocr", "onnxruntime"))


class RapidEngine:
    """The PP-OCRv6 models come inside the package. A page takes about five seconds."""

    def __init__(self, settings: Settings):
        if not ocr_installed():
            raise NotAvailable("OCR is not installed. Run: pip install -r requirements.txt")
        from rapidocr import RapidOCR

        self._engine = RapidOCR(params={"Global.log_level": "error"})

    def read(self, image):
        import numpy

        result = self._engine(numpy.asarray(image.convert("RGB"))[:, :, ::-1])
        if result.boxes is None:
            return []
        found = []
        for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
            across, down = [float(p[0]) for p in box], [float(p[1]) for p in box]
            found.append((text, float(score), (min(across), min(down), max(across), max(down))))
        return found


def tilt_of(boxes) -> float:
    """How far a scanned page leans, as a drop per unit of width.

    On a straight page the text boxes of one line share a height. So try small angles, and keep the one
    that gathers the boxes in the fewest lines. A table on a leaning page would otherwise put a figure
    beside the label of the next row.
    """
    from collections import Counter

    found = [((x0 + x1) / 2, (top + bottom) / 2, bottom - top) for text, _, (x0, top, x1, bottom) in boxes
             if text.strip()]
    if len(found) < 40:
        return 0.0
    step = max(1e-6, sorted(height for _, _, height in found)[len(found) // 4] / 4)

    def gathered(tilt: float) -> float:
        counts = Counter(round((y - tilt * x) / step) for x, y, _ in found)
        return sum(n * n + n * counts.get(k + 1, 0) for k, n in counts.items()) * (1 - abs(tilt) * 4)

    best = max((n / 1000 for n in range(-40, 41)), key=gathered)
    return best if abs(best) >= 0.002 and gathered(best) > gathered(0.0) * 1.08 else 0.0


def words_from_boxes(boxes, scale: float) -> list[Word]:
    """Split each recognised text box into words, sharing width by length."""
    words: list[Word] = []
    boxes = list(boxes)
    tilt = tilt_of(boxes)
    boxes = [(text, sure, (x0, top - tilt * (x0 + x1) / 2, x1, bottom - tilt * (x0 + x1) / 2))
             for text, sure, (x0, top, x1, bottom) in boxes]
    for text, confidence, (x0, top, x1, bottom) in boxes:
        if not text.strip():
            continue
        per_character = (x1 - x0) / len(text)
        position = 0
        for part in text.split():
            start = text.index(part, position)
            position = start + len(part)
            words.append(Word(part, (x0 + start * per_character) * scale, top * scale,
                              (x0 + position * per_character) * scale, bottom * scale, confidence))
    return words


def ocr_page(path: Path, page: PageText, engine: OcrEngine, settings: Settings) -> PageText:
    from ..preview import render_page

    image = render_page(path, page.index, dpi=settings.ocr_dpi)
    words = words_from_boxes(engine.read(image), 72.0 / settings.ocr_dpi)
    return PageText(page.index, page.width, page.height, words, OCR, False, page.printed)
