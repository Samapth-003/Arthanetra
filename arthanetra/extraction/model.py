"""Plain data passed between the PDF reader, OCR and the statement parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

DIRECT, EMBEDDED_OCR, PADDLE_OCR = "direct_text", "embedded_ocr", "paddle_ocr"


@dataclass(slots=True)
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    confidence: float = 1.0

    @property
    def height(self) -> float:
        return self.bottom - self.top


@dataclass(slots=True)
class Line:
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def height(self) -> float:
        return median(w.height for w in self.words)


@dataclass
class PageText:
    """One PDF page. `index` is one-based and unrelated to the printed number."""

    index: int
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    method: str = DIRECT
    needs_ocr: bool = False
    printed: str | None = None
    left: float = 0.0  # where this sheet starts, when one PDF page shows two

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in group_lines(self.words))


def group_lines(words: list[Word]) -> list[Line]:
    """Group words whose vertical centres are close into lines, left to right."""
    if not words:
        return []
    typical = median(w.height for w in words) or 8.0
    lines: list[list[Word]] = []
    centre = None
    for word in sorted(words, key=lambda w: (w.top + w.bottom) / 2):
        middle = (word.top + word.bottom) / 2
        if centre is None or middle - centre > typical * 0.45:
            lines.append([word])
            centre = middle
        else:
            lines[-1].append(word)
            centre += (middle - centre) / len(lines[-1])
    return [Line(sorted(line, key=lambda w: w.x0)) for line in lines]
