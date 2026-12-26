"""Finds financial statements on pages and turns their rows into facts.

The steps, in order:
1. Find title lines such as "Consolidated Balance Sheet".
2. Find the columns of numbers under the title, by their right-hand edges.
3. Read the header above each column to learn its date and length.
4. Match each row label to a metric (see metrics.py) and keep every cell.

Nothing here is specific to one company. When a step is uncertain, the fact is
kept but marked `needs_review`, with the reason.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from ..metrics import Metric, compact, metrics_for
from ..numbers import ParsedNumber, detect_currency, detect_unit, parse_number, to_crore
from .model import DIRECT, Line, PageText, Word, group_lines

CONSOLIDATED, STANDALONE, UNKNOWN = "consolidated", "standalone", "unknown"


@dataclass
class FactCandidate:
    metric_key: str
    row_label: str
    heading: str
    statement: str
    scope: str
    scope_basis: str
    period_end: date | None
    months: int
    currency: str
    original_unit: str
    raw_text: str
    raw_value: Decimal | None
    value: Decimal | None
    unit: str
    decimals: int
    page_index: int
    printed_page: str | None
    bbox: tuple[float, float, float, float]
    label_x0: float
    method: str
    confidence: float
    problems: list[str] = field(default_factory=list)

    @property
    def fiscal_year(self) -> int | None:
        return fiscal_year_of(self.period_end, self.months)

    @property
    def column(self) -> tuple:
        return (self.scope, self.period_end, self.months)


def fiscal_year_of(end: date | None, months: int) -> int | None:
    """Indian fiscal years run April to March, so FY2025 ends in March 2025."""
    if end is None:
        return None
    if months >= 12:
        return end.year
    return end.year if end.month <= 3 else end.year + 1


# ---------------------------------------------------------------- titles

_PREFIX = (r"(?:annexure[a-z0-9]{0,2}|statements?of|statements?|extractsof|extractof|extractfrom|summary|summarised"
           r"|condensed|interim|audited|unaudited|reviewed|abridged|consolidated|standalone|the|of)*")
_TITLES = {
    "balance_sheet": re.compile(rf"^{_PREFIX}(?:balancesheets?|assetsandliabilities)(?P<rest>.*)$"),
    "cash_flow": re.compile(rf"^{_PREFIX}cashflow(?:statements?|s)?(?P<rest>.*)$"),
    "profit_loss": re.compile(
        rf"^{_PREFIX}(?:profitandloss(?:accounts?)?|profitorloss|financialresults)(?P<rest>.*)$"),
}
_TITLE_REST = re.compile(
    r"^(?:contd|continued|for|asat|ason|asof|and|of|quarter|year|period|months?|ended|ending|the|three|six"
    r"|nine|twelve|half|halfyear|\d|st|nd|rd|th|january|february|march|april|may|june|july|august"
    r"|september|october|november|december|mar|jun|sept?|dec|incrores?|inlakhs?|rs|audited|unaudited"
    r"|consolidated|standalone|results|statement)*$")


def match_title(line: Line) -> str | None:
    text = compact(line.text)
    if not 9 <= len(text) <= 130:
        return None
    for statement, pattern in _TITLES.items():
        found = pattern.match(text)
        if found and _TITLE_REST.match(found["rest"]):
            return statement
    return None


def scope_in(text: str) -> str | None:
    squeezed = compact(text)
    consolidated = "consolidated" in squeezed
    standalone = "standalone" in squeezed or "unconsolidated" in squeezed
    if consolidated == standalone:
        return None
    return CONSOLIDATED if consolidated else STANDALONE


# ---------------------------------------------------------------- dates

_MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}
_MONTHS |= {name[:3]: number for name, number in list(_MONTHS.items())} | {"sept": 9}
_NUMERIC_DATE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\W*$")
_NAMED_DATE = re.compile(r"^(?:(\d{1,2})[-./ ]?)?([A-Za-z]{3,9})[-./'’ ]*(\d{4}|\d{2})\W*$")
_YEAR = re.compile(r"^\W?(20\d\d)\W*$")
_YEAR_RANGE = re.compile(r"^(?:FY)?\W?(20\d\d)[-–/](\d{2}|20\d\d)\W*$", re.I)


@dataclass
class DateMark:
    """A date in a header. `x0`..`x1` covers the month as well as the year."""

    year: int
    month: int | None
    x0: float
    x1: float
    anchor: float  # right edge of the year itself
    top: float


def _full_year(text: str) -> int:
    year = int(text)
    return 2000 + year if year < 100 else year


def _phrases(line: Line, gap: float = 11.0) -> list[Line]:
    groups = [[line.words[0]]]
    for before, word in zip(line.words, line.words[1:], strict=False):
        if word.x0 - before.x1 > gap:
            groups.append([])
        groups[-1].append(word)
    return [Line(g) for g in groups]


def _month_name(word: Word) -> int | None:
    return _MONTHS.get(re.sub(r"[^a-z]", "", word.text.lower())) if len(word.text) <= 10 else None


def _month_centres(line: Line) -> dict[int, float]:
    """Centre of the phrase around each month, such as 'As at March 31,'."""
    centres = {}
    for phrase in _phrases(line):
        named = [i for i, w in enumerate(phrase.words) if _month_name(w)]
        for i in named:
            words = phrase.words if len(named) == 1 else phrase.words[i:i + 2]
            centres[id(phrase.words[i])] = (words[0].x0 + words[-1].x1) / 2
    return centres


def _belongs_to_other(option: tuple, mark: DateMark, marks: list[DateMark]) -> bool:
    """True when a month sits squarely over a different year on the same line.

    One "March 31," centred between two years is shared by both. One that is
    directly above only one of them says nothing about the other.
    """
    distance, _, _, middle = option
    others = [abs(middle - (m.x0 + m.x1) / 2) for m in marks
              if m is not mark and abs(m.top - mark.top) < 4]
    return bool(others) and min(others) < 14 and distance > 28


def find_dates(lines: list[Line]) -> list[DateMark]:
    marks: list[DateMark] = []
    months: list[tuple[int, Word, float]] = []  # month, its word, centre of its phrase
    for line in lines:
        centres = _month_centres(line)
        for word in line.words:
            numeric, named = _NUMERIC_DATE.match(word.text), _NAMED_DATE.match(word.text)
            spread, plain = _YEAR_RANGE.match(word.text), _YEAR.match(word.text)
            if numeric and 1 <= int(numeric[2]) <= 12:
                marks.append(DateMark(_full_year(numeric[3]), int(numeric[2]), word.x0, word.x1,
                                      word.x1, word.top))
            elif named and named[2].lower() in _MONTHS:
                marks.append(DateMark(_full_year(named[3]), _MONTHS[named[2].lower()], word.x0,
                                      word.x1, word.x1, word.top))
            elif spread:
                marks.append(DateMark(int(spread[1]) + 1, 3, word.x0, word.x1, word.x1, word.top))
            elif plain:
                marks.append(DateMark(int(plain[1]), None, word.x0, word.x1, word.x1, word.top))
            elif number := _month_name(word):
                months.append((number, word, centres[id(word)]))
    distinct = {number for number, _, _ in months}
    for mark in marks:
        if mark.month is not None or not months:
            continue
        # Prefer a month directly above or beside the year, then a shared one.
        near = [(abs(centre - (mark.x0 + mark.x1) / 2), number, w, centre)
                for number, w, centre in months if w.top <= mark.top + 4]
        near.sort(key=lambda item: item[0])
        claimed = len(months) > 1 and near and _belongs_to_other(near[0], mark, marks)
        if near and near[0][0] < 45 and not claimed:
            _, mark.month, word, _ = near[0]
            mark.x0, mark.x1 = min(mark.x0, word.x0), max(mark.x1, word.x1)
        elif len(distinct) == 1 and not claimed:
            mark.month = next(iter(distinct))
    return marks


# ---------------------------------------------------------------- columns

_SPANS = [
    (9, re.compile(r"nine\W*months?|9\W*months?", re.I)),
    (6, re.compile(r"six\W*months?|half\W*year|6\W*months?", re.I)),
    (3, re.compile(r"three\W*months?|quarter|3\W*months?", re.I)),
    (15, re.compile(r"fifteen\W*months?|15\W*months?", re.I)),
    (12, re.compile(r"twelve\W*months?|\byears?\b|12\W*months?|\bannual\b|\bFY", re.I)),
    (0, re.compile(r"\bas\s+(?:at|on|of)\b", re.I)),
]


@dataclass
class Column:
    right: float
    left: float
    period_end: date | None = None
    months: int | None = None
    x0: float = 0.0  # extent of the header text over this column
    x1: float = 0.0
    translated: bool = False  # repeats a period in another currency


def _is_amount(word: Word) -> bool:
    """True for a number that is neither a dash nor a bare year such as 2025."""
    number = parse_number(word.text)
    return number is not None and not number.is_dash and not _YEAR.match(word.text)


def find_columns(lines: list[Line], width: float) -> list[Column]:
    amounts = sorted((w for line in lines if not find_dates([line]) for w in line.words if _is_amount(w)),
                     key=lambda w: w.x1)
    clusters: list[list[Word]] = []
    for word in amounts:
        if clusters and word.x1 - clusters[-1][-1].x1 <= 4.5:
            clusters[-1].append(word)
        else:
            clusters.append([word])
    needed = max(2, max((len(c) for c in clusters), default=0) * 0.25)
    columns = [Column(right=sorted(w.x1 for w in c)[len(c) // 2], left=min(w.x0 for w in c))
               for c in clusters if len(c) >= needed]
    return [c for c in columns if c.right > width * 0.3]


def _spans_in(lines: list[Line]) -> list[tuple[int, float]]:
    """(months, horizontal centre) for each phrase such as 'Year ended'."""
    best: list[tuple[int, float]] = []
    for line in lines:
        found = []
        for phrase in _phrases(line):
            for months, pattern in _SPANS:
                if pattern.search(phrase.text):
                    found.append((months, (phrase.x0 + phrase.x1) / 2))
                    break
        if len(found) > len(best):
            best = found
    return best


def _assign_spans(columns: list[Column], spans: list[tuple[int, float]]) -> None:
    """Give each column a length. Headings may cover several columns, so try
    every way to divide the columns between them and keep the best centred one."""
    if not spans or len(spans) > len(columns):
        return
    n, k = len(columns), len(spans)

    def divide(start: int, group: int):
        if group == k:
            return (0.0, []) if start == n else None
        best = None
        for end in range(start + 1, n - (k - group - 1) + 1):
            rest = divide(end, group + 1)
            if rest is None:
                continue
            middle = (columns[start].x0 + columns[end - 1].x1) / 2
            cost = abs(middle - spans[group][1]) + rest[0]
            if best is None or cost < best[0]:
                best = (cost, [(start, end), *rest[1]])
        return best

    solution = divide(0, 0)
    if solution:
        for (start, end), (months, _) in zip(solution[1], spans, strict=True):
            for column in columns[start:end]:
                column.months = months


def read_headers(columns: list[Column], header: list[Line], statement: str) -> list[Column]:
    """Attach dates and lengths to columns. Columns with no date are dropped."""
    marks = find_dates(header)
    if not columns or not marks:
        return []
    gaps = [b.right - a.right for a, b in zip(columns, columns[1:], strict=False)]
    reach = min([*gaps, 110.0]) * 0.62
    dated: list[Column] = []
    used: set[int] = set()
    for column in columns:
        options = []
        for i, mark in enumerate(marks):
            if i in used:
                continue
            distance = min(abs(mark.anchor - column.right),
                           abs((mark.x0 + mark.x1) / 2 - (column.left + column.right) / 2))
            if distance <= reach:
                options.append((-round(mark.top), distance, i))
        if not options:
            continue
        # The line closest to the numbers wins, then the nearest mark on it.
        lowest = min(o[0] for o in options)
        _, _, index = min((o for o in options if o[0] - lowest <= 3), key=lambda o: o[1])
        used.add(index)
        mark = marks[index]
        column.x0, column.x1 = mark.x0, mark.x1
        if mark.month:
            column.period_end = date(mark.year, mark.month, monthrange(mark.year, mark.month)[1])
        dated.append(column)
    _assign_spans(dated, _spans_in(header))
    for column in dated:
        if statement == "balance_sheet":
            column.months = 0
        elif column.months == 0:
            column.months = None
    return dated


# ---------------------------------------------------------------- rows

_SECTIONS = re.compile(
    r"^(?:[ivx\d]{0,4}|\([a-z\d]\))?(?:income|expenditure|expenses|profit|appropriations|assets|equity|liabilities"
    r"|non-?currentassets|currentassets|noncurrentliabilities|currentliabilities"
    r"|equityandliabilities|liabilitiesandequity|capitalandliabilities"
    r"|(?:other)?comprehensiveincome.*|.*attributableto.*|.*earningsper.*|weightedaverage.*"
    r"|cashflows?(?:from|used).*)$")
_NOTE = re.compile(r"^(?:\d{1,2}(?:\.\d{1,2}){0,3}|\d{0,2}\(?[a-z\d.]{1,5}\)?|and|&|,|to|schedule)[,;]?$", re.I)


@dataclass
class _Block:
    statement: str
    title: Line
    page: PageText
    lines: list[Line]
    continued: bool = False


def _split_blocks(page: PageText) -> list[_Block]:
    blocks: list[_Block] = []
    for position, line in enumerate(group_lines(page.words)):
        # A real statement is titled near the top. Lower down, the same words
        # usually introduce a note, whose table must not be read as a statement.
        statement = match_title(line) if position < 16 else None
        if statement:
            contd = bool(re.search(r"contd|continued", compact(line.text)))
            blocks.append(_Block(statement, line, page, [], contd))
        elif blocks:
            blocks[-1].lines.append(line)
    return blocks


def _amounts(line: Line, columns: list[Column], tolerance: float):
    """Pair the numbers in a line with columns.

    Returns ({column index: (number, words, problem)}, words that form the label).
    """
    found: dict[int, tuple[ParsedNumber, list[Word], str | None]] = {}
    taken: set[int] = set()
    for i, word in enumerate(line.words):
        number = parse_number(word.text)
        if number is None:
            continue
        index = min(range(len(columns)), key=lambda c: abs(columns[c].right - word.x1))
        if abs(columns[index].right - word.x1) > tolerance:
            continue
        words, problem = [word], None
        before = line.words[i - 1] if i else None
        if (before and i - 1 not in taken and 0 <= word.x0 - before.x1 < 4
                and re.fullmatch(r"\d{3}(?:,\d{2,3})*", word.text)
                and re.fullmatch(r"\(?\d{1,3}(?:,\d{2,3})*,?", before.text)
                and before.x0 >= columns[index].left - 12):
            # "15 391": one number broken by a stray space in the PDF.
            joined = parse_number(before.text.rstrip(",") + "," + word.text)
            if joined and joined.value is not None:
                number = ParsedNumber(f"{before.text} {word.text}", joined.value, joined.decimals)
                words, problem = [before, word], "The number is split in the PDF."
                taken.add(i - 1)
        taken.add(i)
        found[index] = (number, words, problem)
    first_left = min((min(w.x0 for w in item[1]) for item in found.values()), default=1e9)
    label = [w for i, w in enumerate(line.words) if i not in taken and w.x1 <= first_left + 1]
    return found, label


def _strip_notes(label: list[Word]) -> list[Word]:
    """Remove note references such as '2.18' from the end of a row label."""
    words = list(label)
    while len(words) > 1 and _NOTE.match(words[-1].text):
        gap = words[-1].x0 - words[-2].x1
        if gap < 9 and not any(c.isdigit() for c in words[-1].text) and words[-1].text not in "and&,":
            break
        words.pop()
    return words


def _match(metrics: list[Metric], statement: str, label: str, section: str) -> Metric | None:
    text = compact(label)
    context = f"{section}|{text}"
    for metric in metrics:
        if metric.statement != statement or not metric.pattern.match(text):
            continue
        if metric.section and not (metric.section.search(section) or metric.section.search(text)):
            continue
        if metric.not_section and metric.not_section.search(context):
            continue
        return metric
    return None


@dataclass
class _Carry:
    """What a continuation page inherits from the page before it."""

    page_index: int = -9
    scope: str = UNKNOWN
    basis: str = "unknown"
    unit: str | None = None
    currency: str | None = None
    columns: list[Column] = field(default_factory=list)


def extract_facts(pages: list[PageText], profile: str, annual: bool) -> list[FactCandidate]:
    """Read every statement in the document. `annual` is the filing type."""
    metrics = metrics_for(profile)
    scopes = _page_scopes(pages)
    facts: list[FactCandidate] = []
    carry: dict[str, _Carry] = {}
    previous: list[_Block] = []
    for page in pages:
        blocks = _split_blocks(page)
        if not blocks and previous and previous[-1].statement == "cash_flow":
            # A long cash flow statement often continues with no title at all.
            blocks = [_Block("cash_flow", previous[-1].title, page, group_lines(page.words), True)]
            previous = []
        else:
            previous = blocks
        for block in blocks:
            facts += _read_block(block, metrics, scopes, carry, annual)
    if profile == "bank":
        facts += _read_ratios(pages, metrics, scopes, annual)
    facts = _drop_repeats(facts)
    run_checks(facts)
    return facts


def _page_scopes(pages: list[PageText]) -> dict[int, str]:
    """Scope named by a page itself: its title, header or the auditor's sentence."""
    result = {}
    for page in pages:
        lines = group_lines(page.words)
        titles = [scope_in(line.text) for line in lines if match_title(line)]
        header = [scope_in(line.text) for line in lines[:2] + lines[-2:] if len(line.words) <= 16]
        notes = [scope_in(m) for m in re.findall(
            r"(?:standalone|consolidated)financial(?:statements|results)", compact(page.text))]
        for group in (titles, header, notes):
            named = {s for s in group if s}
            if len(named) == 1:
                result[page.index] = named.pop()
                break
    return result


def _scope_of(block: _Block, scopes: dict[int, str], carry: _Carry) -> tuple[str, str]:
    own = scope_in(block.title.text)
    if own:
        return own, "stated"
    index = block.page.index
    if index in scopes:
        return scopes[index], "stated"
    if block.continued and carry.page_index == index - 1 and carry.scope != UNKNOWN:
        return carry.scope, carry.basis
    # Some reports print the scope only on the facing page. Accept it only when
    # the nearest pages before and after agree.
    before = next((scopes[i] for i in range(index - 1, index - 7, -1) if i in scopes), None)
    after = next((scopes[i] for i in range(index + 1, index + 4) if i in scopes), None)
    if after and (before == after or before is None):
        return after, "inferred"
    return UNKNOWN, "unknown"


def _read_block(block, metrics, scopes, carry_by_statement, annual) -> list[FactCandidate]:
    page, statement = block.page, block.statement
    carry = carry_by_statement.setdefault(statement, _Carry())
    columns = find_columns(block.lines, page.width)
    if not columns:
        return []
    gaps = [b.right - a.right for a, b in zip(columns, columns[1:], strict=False)]
    tolerance = min(9.0, min(gaps, default=60.0) * 0.3)
    def has_data(line: Line) -> bool:
        return not find_dates([line]) and any(
            _is_amount(w) and min(abs(c.right - w.x1) for c in columns) <= tolerance for w in line.words)

    first_data = next((i for i, line in enumerate(block.lines) if has_data(line)), 0)
    if first_data > 16:
        return []
    header = block.lines[:first_data]
    dated = read_headers(columns, header, statement)
    if not dated and len(columns) == 1:
        return []
    follows = carry.page_index == page.index - 1
    if not dated and follows and carry.columns:
        # Continuation page without its own header: reuse columns in order.
        if len(carry.columns) == len(columns):
            dated = [replace(old, right=new.right, left=new.left)
                     for old, new in zip(carry.columns, columns, strict=True)]
    if not dated:
        return []

    title_text = block.title.text
    scope, basis = _scope_of(block, scopes, carry)
    if "consolidated" in (h := compact(" ".join(x.text for x in header))) and "standalone" in h:
        scope, basis = UNKNOWN, "unknown"  # both scopes side by side in one table
    caption = " ".join([title_text, *(x.text for x in header)])
    top = " ".join(x.text for x in group_lines(page.words)[:8])
    unit = detect_unit(caption) or detect_unit(top) or (carry.unit if follows else None)
    currency = detect_currency(caption, unit) or (carry.currency if follows else None)
    if currency is None and any(re.search(r"\d,\d\d,\d", w.text)
                                for line in block.lines for w in line.words):
        currency = "INR"  # 1,23,456 grouping is only used for rupee amounts
    title_span = next((m for m, p in _SPANS if p.search(title_text)), None)
    for column in dated:
        if column.months is None:
            column.months = title_span if title_span else (12 if annual else None)
    if re.search(r"convenience|translation|usdollar|us\$", compact(caption)):
        # Some reports repeat the last year in US dollars. It is not a new figure.
        for index, column in enumerate(dated):
            column.translated = any(c.period_end == column.period_end and c.months == column.months
                                    for c in dated[:index])
    carry_by_statement[statement] = _Carry(page.index, scope, basis, unit, currency, dated)

    facts: list[FactCandidate] = []
    done: set[str] = set()
    section, pending = "", ""
    for line in block.lines:
        cells, label_words = _amounts(line, dated, tolerance)
        in_header = line in header
        label = " ".join(w.text for w in _strip_notes(label_words))
        if not cells or (in_header and find_dates([line])):
            text = compact(" ".join(w.text for w in _strip_notes(line.words)))
            if _SECTIONS.match(text):
                section, pending = text, ""
            elif not in_header:
                pending = line.text
            continue
        metric = _match(metrics, statement, label, section)
        used_label = label
        if metric is None and pending:
            used_label = f"{pending} {label}".strip()
            metric = _match(metrics, statement, used_label, section)
        pending = ""
        if metric is None or metric.key in done:
            continue
        done.add(metric.key)
        for index, (number, words, problem) in cells.items():
            if dated[index].translated:
                continue
            facts.append(_make_fact(metric, used_label, title_text, statement, scope, basis,
                                    dated[index], unit, currency, number, words, problem, page,
                                    min((w.x0 for w in label_words), default=line.x0)))
    return facts


def _make_fact(metric, label, title, statement, scope, basis, column, unit, currency, number,
               words, problem, page, label_x0) -> FactCandidate:
    problems = [problem] if problem else []
    target, original = "crore", unit or "unknown"
    value = number.value
    if metric.kind == "money":
        if unit is None:
            problems.append("The unit (crore, lakh, million) was not found.")
        if currency not in (None, "INR"):
            target = original
        elif value is not None and unit:
            value = to_crore(value, unit)
    else:
        target = original = metric.kind
    if currency is None:
        problems.append("The currency was not found.")
    if scope == UNKNOWN:
        problems.append("Consolidated or standalone could not be decided.")
    if column.period_end is None:
        problems.append("The period could not be read from the column header.")
    if column.months is None:
        problems.append("Quarter or year could not be read from the column header.")
    confidence = min(w.confidence for w in words)
    if page.method != DIRECT:
        problems.append("Read by OCR.")
    box = (min(w.x0 for w in words), min(w.top for w in words),
           max(w.x1 for w in words), max(w.bottom for w in words))
    return FactCandidate(
        metric.key, label, title, statement, scope, basis, column.period_end,
        -1 if column.months is None else column.months, currency or "INR", original, number.raw,
        number.value, value, target, number.decimals, page.index, page.printed, box, label_x0,
        page.method, confidence, problems)


_RATIO_ROW = re.compile(r"gross\s*(?:npa|non[- ]?performing)|net\s*(?:npa|non[- ]?performing)", re.I)


def _read_ratios(pages, metrics, scopes, annual) -> list[FactCandidate]:
    """Gross and net NPA percentages, which banks print in ratio tables."""
    facts = []
    for page in pages:
        lines = group_lines(page.words)
        rows = [i for i, line in enumerate(lines) if _RATIO_ROW.search(line.text)
                and any(re.fullmatch(r"\(?\d{1,2}\.\d{1,2}\)?%?", w.text) for w in line.words)]
        for i in rows:
            line = lines[i]
            values = [w for w in line.words if re.fullmatch(r"\d{1,2}\.\d{1,2}%?", w.text)]
            label_words = [w for w in line.words if w.x1 < values[0].x0]
            label = " ".join(w.text for w in label_words)
            label = re.sub(r"^\W*(?:\(?[a-z\d]{1,3}\)|[ivx\d]{1,3}[.)])\s*", "", label, flags=re.I)
            metric = _match(metrics, "disclosure", label, "")
            if metric is None or not label_words:
                continue
            columns = [Column(right=w.x1, left=w.x0) for w in values]
            header = [x for x in lines[max(0, i - 25):i] if find_dates([x]) or _spans_in([x])]
            scope, basis = _section_scope(page.index, scopes)
            dated = read_headers(columns, header[-4:], "disclosure")
            nearest = next((x for x in reversed(lines[max(0, i - 6):i])
                            if "currentyearpreviousyear" in compact(x.text)), None)
            page_dates = find_dates(lines[:6])
            if nearest and len(columns) == 2 and len({(d.year, d.month) for d in page_dates}) == 1:
                # "Current Year | Previous Year", dated by the heading of the page.
                year, month = page_dates[0].year, page_dates[0].month or 3
                dated = [replace(c, period_end=date(y, month, monthrange(y, month)[1]))
                         for c, y in zip(columns, (year, year - 1), strict=True)]
            for column in dated:
                word = next(w for w in values if w.x1 == column.right)
                column.months = 0  # a ratio on a date
                fact = _make_fact(metric, label, "Asset quality ratios", "disclosure",
                                  scope, basis, column, "percent",
                                  "INR", parse_number(word.text), [word], None, page,
                                  label_words[0].x0)
                facts.append(fact)
    return facts


def _section_scope(index: int, scopes: dict[int, str]) -> tuple[str, str]:
    """Scope of a page inside the notes, from the pages around it."""
    if index in scopes:
        return scopes[index], "stated"
    before = [scopes[i] for i in range(index - 1, index - 41, -1) if i in scopes][:3]
    after = [scopes[i] for i in range(index + 1, index + 41) if i in scopes][:3]
    if len(before) == len(after) == 3 and len({*before, *after}) == 1:
        return before[0], "inferred"
    return UNKNOWN, "unknown"


def _drop_repeats(facts: list[FactCandidate]) -> list[FactCandidate]:
    """Keep one copy of a cell printed twice. If copies differ, keep and flag both."""
    kept: dict[tuple, FactCandidate] = {}
    result = []
    for fact in facts:
        key = (fact.metric_key, *fact.column, fact.unit)
        first = kept.get(key)
        if first is None:
            kept[key] = fact
            result.append(fact)
        elif first.value != fact.value and fact.period_end:
            note = "This report prints two different values for the same item."
            for item in (first, fact):
                if note not in item.problems:
                    item.problems.append(note)
            result.append(fact)
    return result


# ---------------------------------------------------------------- checks

# (name, left-hand keys, right-hand keys): the two sides must be equal.
_IDENTITIES = [
    ("Revenue + other income = total income",
     ("revenue_from_operations", "other_income"), ("total_income",)),
    ("Assets = equity and liabilities", ("total_assets",), ("total_equity_and_liabilities",)),
    ("Equity + liabilities = total",
     ("total_equity", "total_non_current_liabilities", "total_current_liabilities"),
     ("total_equity_and_liabilities",)),
    ("Equity + liabilities = total", ("total_equity", "total_liabilities"),
     ("total_equity_and_liabilities",)),
    ("Interest earned + other income = total income",
     ("bank_interest_earned", "bank_other_income"), ("bank_total_income",)),
    ("Bank costs add up",
     ("bank_interest_expended", "bank_operating_expenses", "bank_provisions"),
     ("bank_total_expenditure",)),
    ("Bank assets = capital and liabilities", ("bank_total_assets",), ("bank_total_liabilities",)),
]


def tolerance_for(facts: list[FactCandidate]) -> Decimal:
    """Rounding allowance: half of the last printed digit for each figure."""
    step = Decimal(0)
    for fact in facts:
        digit = Decimal(1).scaleb(-fact.decimals)
        step += (to_crore(digit, fact.original_unit)
                 if fact.unit == "crore" and fact.original_unit != "unknown" else digit) / 2
    return step


def run_checks(facts: list[FactCandidate]) -> Counter:
    """Test accounting identities. A failure sends every figure in it to review."""
    outcome: Counter = Counter()
    groups: dict[tuple, dict[str, FactCandidate]] = {}
    for fact in facts:
        groups.setdefault((*fact.column, fact.unit), {}).setdefault(fact.metric_key, fact)
    for group in groups.values():
        for name, left, right in _IDENTITIES:
            used = [group.get(k) for k in (*left, *right)]
            if any(f is None or f.value is None for f in used):
                continue
            total = sum((group[k].value for k in left), Decimal(0))
            gap = abs(total - group[right[0]].value)
            if gap <= tolerance_for(used):
                outcome["passed"] += 1
                for fact in used:
                    # Two independent readings agree, so OCR figures are supported.
                    if fact.problems == ["Read by OCR."] and fact.confidence >= 0.95:
                        fact.problems = []
            elif "total_current_liabilities" in left and "total_liabilities" in group:
                # A third group, such as liabilities held for sale, can sit between
                # the parts. The printed total is checked by the next rule instead.
                continue
            else:
                outcome["failed"] += 1
                for fact in used:
                    fact.problems.append(f"Check failed: {name} (difference {gap:f}).")
        before, after = group.get("profit_before_tax"), group.get("profit_for_year")
        owners = group.get("profit_attributable_owners")
        if after and owners and after.value is not None and owners.value is not None:
            if abs(owners.value - after.value) > abs(after.value) and before:
                owners.problems.append("Differs greatly from total profit.")
    return outcome
