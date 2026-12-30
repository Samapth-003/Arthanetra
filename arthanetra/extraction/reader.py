"""Turns a PDF file into PageText objects, with limits on size and time."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..config import PROJECT_ROOT, Settings
from ..errors import InvalidDocument
from .model import DIRECT, EMBEDDED_OCR, PageText, Word, group_lines


def check_signature(data_or_path: bytes | Path, settings: Settings) -> None:
    """Reject files that are not PDFs or are too large, before any parsing."""
    if isinstance(data_or_path, bytes):
        head, size = data_or_path[:1024], len(data_or_path)
    else:
        size = data_or_path.stat().st_size
        with open(data_or_path, "rb") as handle:
            head = handle.read(1024)
    if b"%PDF-" not in head:
        raise InvalidDocument("This file is not a PDF: the PDF signature is missing.")
    if size > settings.max_pdf_mb * 1024 * 1024:
        raise InvalidDocument(f"This PDF is larger than the {settings.max_pdf_mb} MB limit.")


def _run_worker(path: Path, args: list[str], deadline: float):
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "out.json"
        command = [sys.executable, "-m", "arthanetra.extraction.worker",
                   str(Path(path).resolve()), *args, str(out)]
        try:
            done = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True,
                                  timeout=max(0.01, deadline - time.monotonic()), check=False)
        except subprocess.TimeoutExpired:
            raise InvalidDocument("Reading this PDF took too long and was stopped.") from None
        if done.returncode or not out.exists():
            raise InvalidDocument("This PDF is damaged, encrypted or cannot be read.")
        return json.loads(out.read_text(encoding="utf-8"))


def count_pages(path: Path, settings: Settings) -> int:
    return _run_worker(path, ["count", "0"], time.monotonic() + settings.parser_timeout_seconds)


def read_links(path: Path, settings: Settings) -> list[str]:
    return _run_worker(path, ["links", "0"], time.monotonic() + settings.parser_timeout_seconds)


def read_lines(path: Path, settings: Settings, most: int) -> list[str]:
    """The text lines of the first pages of a simple document."""
    last = min(most, count_pages(path, settings))
    raw = _run_worker(path, ["1", str(last)], time.monotonic() + settings.parser_timeout_seconds)
    return [line.text for page in pages_from(raw) for line in group_lines(page.words)]


def read_pdf(path: Path, settings: Settings) -> list[PageText]:
    check_signature(path, settings)
    deadline = time.monotonic() + settings.parser_timeout_seconds
    count = _run_worker(path, ["count", "0"], deadline)
    if not 1 <= count <= settings.max_pages:
        raise InvalidDocument(
            f"This PDF has {count} pages. The limit is {settings.max_pages} pages.")
    size = max(10, -(-count // (settings.parser_workers * 2)))
    ranges = [(s, min(s + size - 1, count)) for s in range(1, count + 1, size)]
    with ThreadPoolExecutor(settings.parser_workers) as pool:
        parts = list(pool.map(
            lambda r: _run_worker(path, [str(r[0]), str(r[1])], deadline), ranges))
    pages = pages_from([raw for part in parts for raw in part])
    assign_printed_pages(pages)
    return pages


def pages_from(raws: list[dict]) -> list[PageText]:
    """Mark pages whose letters are drawn as shapes, with a hidden text layer behind them.

    A border or logo repeats on many pages with about the same number of shapes, so
    that number is taken away first. Otherwise a decorated report looks scanned.
    """
    common = Counter(round(raw["curves"], -2) for raw in raws)
    usual = [n for n, count in common.items() if count >= max(3, len(raws) * 0.04)]

    def outlined(raw: dict) -> bool:
        decoration = max((n for n in usual if n <= raw["curves"] + 50), default=0)
        return raw["curves"] - decoration > max(1000, raw["characters"] * 0.8)

    return [_to_page({**raw, "outlined": outlined(raw)}) for raw in raws]


def _to_page(raw: dict) -> PageText:
    words = [Word(*w) for w in raw["words"]]
    characters = sum(len(w.text) for w in words)
    damaged = sum(w.text.count("\ufffd") + len(re.findall(r"\(cid:\d+\)", w.text)) for w in words)
    page = PageText(raw["index"], raw["width"], raw["height"], words)
    if characters < 40:
        page.needs_ocr = raw["image_share"] > 0.3
    elif damaged > characters * 0.05:
        page.needs_ocr = True
    elif raw["image_share"] > 0.85 or raw["outlined"]:
        # A scan that already carries a hidden text layer made by scanner software.
        # The text is usable, but it is OCR output and must be labelled so.
        page.method = EMBEDDED_OCR
    return page


def assign_printed_pages(pages: list[PageText]) -> None:
    """Find printed page numbers in headers and footers.

    A number counts only if at least three pages share the same distance
    between PDF page and printed page, so a stray figure is not mistaken for one.
    """
    candidates: dict[int, set[int]] = {}
    offsets: Counter[int] = Counter()
    for page in pages:
        lines = group_lines(page.words)
        found: set[int] = set()
        for line in lines[:3] + lines[-3:]:
            for word in (line.words[0], line.words[-1]):
                if re.fullmatch(r"\d{1,4}", word.text):
                    found.add(int(word.text))
        candidates[page.index] = found
        offsets.update(n - page.index for n in found)
    for page in pages:
        best = max((n for n in candidates[page.index] if offsets[n - page.index] >= 3),
                   key=lambda n: offsets[n - page.index], default=None)
        page.printed = str(best) if best is not None else None


__all__ = ["DIRECT", "check_signature", "read_pdf", "assign_printed_pages"]
