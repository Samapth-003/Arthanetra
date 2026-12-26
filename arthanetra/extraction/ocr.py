"""Optional OCR with PaddleOCR. Install with: pip install -r requirements-ocr.txt"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Protocol

from ..config import Settings
from ..errors import NotAvailable
from .model import PADDLE_OCR, PageText, Word


class OcrEngine(Protocol):
    def read(self, image) -> list[tuple[str, float, tuple[float, float, float, float]]]:
        """Return (text, confidence, (x0, top, x1, bottom)) in image pixels."""


def ocr_installed() -> bool:
    return all(importlib.util.find_spec(m) for m in ("paddle", "paddleocr"))


class PaddleEngine:
    """Models are downloaded once, from Hugging Face, then used offline."""

    def __init__(self, settings: Settings):
        if not ocr_installed():
            raise NotAvailable("OCR is not installed. Run: pip install -r requirements-ocr.txt")
        os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "huggingface")
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        from huggingface_hub import snapshot_download
        from paddleocr import PaddleOCR

        def local(model: str) -> str:
            return snapshot_download(f"PaddlePaddle/{model}", cache_dir=settings.model_dir,
                                     local_files_only=settings.models_offline)

        # enable_mkldnn=False avoids a oneDNN crash in paddlepaddle 3.3 on CPUs.
        self._engine = PaddleOCR(
            text_detection_model_name=settings.ocr_det_model,
            text_detection_model_dir=local(settings.ocr_det_model),
            text_recognition_model_name=settings.ocr_rec_model,
            text_recognition_model_dir=local(settings.ocr_rec_model),
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, enable_mkldnn=False)

    def read(self, image):
        import numpy

        result = self._engine.predict(numpy.asarray(image.convert("RGB"))[:, :, ::-1])[0]
        return [(t, float(s), tuple(float(v) for v in b))
                for t, s, b in zip(result["rec_texts"], result["rec_scores"],
                                   result["rec_boxes"], strict=True)]


def words_from_boxes(boxes, scale: float) -> list[Word]:
    """Split each recognised text box into words, sharing width by length."""
    words: list[Word] = []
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
    return PageText(page.index, page.width, page.height, words, PADDLE_OCR, False, page.printed)
