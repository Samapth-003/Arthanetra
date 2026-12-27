"""Splits pages into passages that keep a heading with the text below it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

from ..extraction.model import Line, PageText, Word, group_lines
from ..extraction.statements import match_title, scope_in, split_sheets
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


def _separate(sides: list[list[Line]]) -> bool:
    """True when the two sides are different texts, False when they are one table."""
    prose = [_is_prose(side) for side in sides]
    if all(prose):
        return True
    if not any(prose):
        return False
    # Text beside a chart. In a table, each number stands level with its label.
    # Labels in a chart have their own spacing, so most are not level with the text.
    text, other = sides if prose[0] else sides[::-1]
    if len(text) < 4 or not other or sum(len(line.words) for line in text) / len(text) < 5:
        return False
    middles = [(line.top + line.bottom) / 2 for line in text]
    level = sum(min(abs((line.top + line.bottom) / 2 - m) for m in middles) < 1.2 for line in other)
    return level < len(other) * 0.5


def _widest_break(lines: list[Line]) -> int | None:
    """Position of the largest empty band between lines, if it is clearly larger than usual."""
    gaps = [after.top - before.bottom for before, after in zip(lines, lines[1:], strict=False)]
    if len(gaps) < 4:
        return None
    place = max(range(1, len(gaps) - 1), key=lambda i: gaps[i])
    return place + 1 if gaps[place] > max(6.0, 2.2 * median(gaps)) else None


def reading_order(words: list[Word], depth: int = 0) -> list[Line]:
    """Lines in the order a person reads them, one column after another."""
    lines = group_lines(words)
    if depth >= 8 or len(words) < 30:
        return lines
    left, right = min(w.x0 for w in words), max(w.x1 for w in words)
    options = []
    for step in range(20, 81):
        x = left + (right - left) * step / 100
        crossing = [any(w.x0 < x + 3 and w.x1 > x - 3 for w in line.words) for line in lines]
        share = sum(crossing) / len(lines)
        if share <= 0.35:
            options.append((share, abs(step - 50), x, crossing))
    for _, _, x, crossing in sorted(options, key=lambda o: o[:2])[:3]:
        members = [w for line, crossed in zip(lines, crossing, strict=True) if not crossed for w in line.words]
        sides = [group_lines([w for w in members if w.x1 <= x]), group_lines([w for w in members if w.x0 >= x])]
        if all(sides) and _separate(sides):
            break
    else:
        # No column runs down the whole area. Its upper and lower parts may still have columns.
        place = _widest_break(lines) if options or depth == 0 or len(lines) > 12 else None
        if place is None:
            return lines
        return [line for part in (lines[:place], lines[place:])
                for line in reading_order([w for x in part for w in x.words], depth + 1)]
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
    for page in (sheet for whole in pages for sheet in split_sheets(whole)):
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
