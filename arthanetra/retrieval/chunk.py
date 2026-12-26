"""Splits pages into passages that keep a heading with the text below it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

from ..extraction.model import Line, PageText, Word, group_lines
from ..extraction.statements import match_title, scope_in
from ..numbers import parse_number

# all-MiniLM-L6-v2 reads 256 word pieces. About 900 characters of report text
# stays below that; embed.py handles the few passages that do not.
MAX_CHARS = 900

# Text in a PDF that tries to give an AI instructions. Such a passage is still
# shown as evidence, but is never given to the language model.
_INJECTION = re.compile(
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) (?:instructions?|prompts?)"
    r"|disregard (?:all |the )?(?:previous|above|prior)|you are now\b|system prompt|<\|im_(?:start|end)\|>"
    r"|as an ai (?:language )?model|\[/?INST\]|do not (?:tell|inform) the user"
    r"|reveal (?:your|the) (?:prompt|instructions|password)", re.I)


@dataclass
class Chunk:
    page_index: int
    printed_page: str | None
    heading: str
    text: str
    scope: str
    method: str
    suspicious: bool
    bbox: tuple[float, float, float, float]


def _is_prose(lines: list[Line]) -> bool:
    words = [w for line in lines for w in line.words]
    if len(words) < 15 or not lines:
        return False
    numeric = sum(parse_number(w.text) is not None for w in words) / len(words)
    return numeric < 0.3 and len(words) / len(lines) >= 3


def reading_order(words: list[Word], depth: int = 0) -> list[Line]:
    """Lines in the order a person reads them, one column after another."""
    lines = group_lines(words)
    if depth >= 2 or len(words) < 40:
        return lines
    left, right = min(w.x0 for w in words), max(w.x1 for w in words)
    best = None
    for step in range(20, 81):
        x = left + (right - left) * step / 100
        crossing = [any(w.x0 < x + 3 and w.x1 > x - 3 for w in line.words) for line in lines]
        share = sum(crossing) / len(lines)
        if share <= 0.35 and (best is None or (share, abs(step - 50)) < best[0]):
            best = ((share, abs(step - 50)), x, crossing)
    if best is None:
        return lines
    _, x, crossing = best
    split = [line for line, crossed in zip(lines, crossing, strict=True) if not crossed]
    sides = [[Line(part) for line in split if (part := [w for w in line.words if side(w)])]
             for side in (lambda w: w.x1 <= x, lambda w: w.x0 >= x)]
    if not all(_is_prose(side) for side in sides):
        return lines  # a table: its rows must stay whole
    ordered: list[Line] = []
    run: list[Line] = []

    def flush():
        members = [w for line in run for w in line.words]
        for part in ([w for w in members if w.x1 <= x], [w for w in members if w.x0 >= x]):
            if part:
                ordered.extend(reading_order(part, depth + 1))
        run.clear()

    for line, crossed in zip(lines, crossing, strict=True):
        if crossed:
            flush()
            ordered.append(line)
        else:
            run.append(line)
    flush()
    return ordered


def _is_heading(line: Line, body: float) -> bool:
    text = line.text.strip()
    if not 3 <= len(text) <= 110 or text[-1] in ".;,:" or len(line.words) > 14:
        return False
    if not re.search(r"[A-Za-z]{3}", text) or text[0].islower():
        return False
    return line.height > body * 1.12 or bool(match_title(line)) or bool(
        re.match(r"^\d{1,2}(?:\.\d{1,2}){0,2}\.?\s+[A-Z][a-z]+", text) and len(line.words) <= 9
        and not any(parse_number(w.text) for w in line.words[1:]))


def _make_chunk(page: PageText, heading: str, page_scope: str, lines: list[Line]) -> Chunk | None:
    if sum(len(line.text) for line in lines) < 60:
        return None
    # Join words that were hyphenated at the end of a line.
    text = re.sub(r"(\w)-\n([a-z])", r"\1\2", "\n".join(line.text for line in lines))
    return Chunk(
        page.index, page.printed, heading, text, scope_in(heading) or page_scope, page.method,
        bool(_INJECTION.search(re.sub(r"\s+", " ", text))),
        (min(x.x0 for x in lines), min(x.top for x in lines),
         max(x.x1 for x in lines), max(x.bottom for x in lines)))


def chunk_pages(pages: list[PageText]) -> list[Chunk]:
    chunks: list[Chunk | None] = []
    heading = ""  # carried over page breaks, so a long note keeps its title
    for page in pages:
        lines = reading_order(page.words)
        if not lines:
            continue
        body = median(line.height for line in lines)
        page_scope = scope_in(" ".join(line.text for line in lines[:3])) or "unknown"
        buffer: list[Line] = []
        after_heading = False
        for line in lines:
            if _is_heading(line, body):
                chunks.append(_make_chunk(page, heading, page_scope, buffer))
                buffer = []
                joined = f"{heading} {line.text}" if after_heading and len(heading) < 80 else line.text
                heading, after_heading = joined[:200], True
                continue
            after_heading = False
            size = sum(len(x.text) + 1 for x in buffer)
            full = size + len(line.text) > MAX_CHARS
            tidy = size > MAX_CHARS * 0.7 and buffer[-1].text.rstrip().endswith(".")
            if full or tidy:
                chunks.append(_make_chunk(page, heading, page_scope, buffer))
                buffer = []
            buffer.append(line)
        chunks.append(_make_chunk(page, heading, page_scope, buffer))
    return [c for c in chunks if c]
