"""Reads the quarterly results table that every listed company files.

SEBI fixes the form of this table. The columns are this quarter, the quarter
before, the same quarter a year ago, the year so far, the same part of last
year, and the last full year. The rows run from revenue down to earnings per share.

That fixed form allows strong checks, so a misread digit is noticed:
* the first quarter plus the second quarter must equal the half year;
* revenue plus other income must equal total income;
* the full-year column must agree with the annual report, when there is one.

A figure that fails a check is kept, but marked for review and not shown as sure.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import chain
from statistics import median

from ..metrics import compact, plain_label
from ..numbers import detect_unit, to_crore
from .model import Line, PageText, Word, group_lines
from .statements import CONSOLIDATED, STANDALONE, UNKNOWN, FactCandidate

Period = tuple[date, int]  # (last day, number of months)

NOT_ADDING = "The quarters do not add up to the year so far."
NOT_TOTAL = "Revenue and other income do not add up to total income."
NOT_ANNUAL = "The full-year column differs from the annual report."
NO_UNIT = "The unit (crore, lakh, million) was not found."
NOT_AFTER_TAX = "Profit is far from profit before tax less tax."
NOT_A_QUARTER = "This is not a likely share of the year's figure in the annual report."
NOT_PER_SHARE = "The earnings per share do not fit the profit."
UNSURE_COLUMNS = "The periods of the columns could not be confirmed."


# ---------------------------------------------------------------- periods


def month_end(year: int, month: int) -> date:
    return (date(year + month // 12, month % 12 + 1, 1)) - timedelta(days=1)


def shift(end: date, months: int) -> date:
    """The month end that lies `months` later (or earlier, when negative)."""
    index = end.year * 12 + end.month - 1 + months
    return month_end(index // 12, index % 12 + 1)


def periods_of(quarter: date) -> dict[str, Period]:
    """The columns that a filing for this quarter can have."""
    so_far = {6: 3, 9: 6, 12: 9, 3: 12}[quarter.month]
    found = {"now": (quarter, 3), "before": (shift(quarter, -3), 3), "last_year": (shift(quarter, -12), 3)}
    if so_far > 3:
        found |= {"so_far": (quarter, so_far), "last_so_far": (shift(quarter, -12), so_far)}
    if so_far < 12:
        found["full_year"] = (shift(quarter, -so_far), 12)
    return found


def annual_column(place, quarter: date) -> str | None:
    """The column that holds a whole year, which the annual report also prints."""
    if "full_year" in place:
        return "full_year"
    return "so_far" if quarter.month == 3 and "so_far" in place else None


def layouts(quarter: date) -> list[tuple[str, ...]]:
    """The usual orders of the columns, most common first."""
    if quarter.month == 6:
        return [("now", "before", "last_year", "full_year"), ("now", "last_year", "before", "full_year"),
                ("now", "last_year", "full_year"), ("now", "before", "last_year"),
                ("now", "full_year", "last_year")]
    if quarter.month == 3:
        return [("now", "before", "last_year", "so_far", "last_so_far"),
                ("now", "last_year", "before", "so_far", "last_so_far"),
                ("now", "last_year", "so_far", "last_so_far"), ("now", "so_far", "last_year")]
    return [("now", "before", "last_year", "so_far", "last_so_far", "full_year"),
            ("now", "last_year", "before", "so_far", "last_so_far", "full_year"),
            ("now", "last_year", "so_far", "last_so_far", "before", "full_year"),
            ("now", "before", "last_year", "so_far", "last_so_far"),
            ("now", "before", "last_year", "so_far", "full_year"),
            ("now", "last_year", "so_far", "last_so_far", "full_year"),
            ("now", "so_far", "last_year", "last_so_far", "full_year"),
            ("now", "last_year", "so_far", "last_so_far"),
            ("now", "so_far", "last_year", "full_year"),
            ("now", "so_far", "last_year")]


_MONTH = {name: i for i, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_ENDED = re.compile(
    r"(?i)(?:quarter|months|half.?year|year)[^.]{0,60}?end(?:ed|ing)\s*(?:on\s*)?"
    r"(?:(\d{1,2})(?:st|nd|rd|th)?\s*)?(march|june|september|december|mar|jun|sept?|dec)[a-z]*\.?,?\s*"
    r"(?:\d{1,2}(?:st|nd|rd|th)?,?\s*)?(20\d\d)")


def stated_quarter(pages: list[PageText]) -> date | None:
    """The quarter named most often on the first pages: "for the quarter ended September 30, 2026"."""
    text = re.sub(r"\s+", " ", " ".join(p.text for p in pages[:12]))
    ends = Counter(month_end(int(m[3]), _MONTH[m[2][:3].lower()]) for m in _ENDED.finditer(text))
    if not ends:
        return None
    # The filing also names last year's periods, but it names its own quarter at least as often.
    most = max(ends.values())
    return max(end for end, n in ends.items() if n >= most * 0.6)


def looks_like_results(page: PageText) -> bool:
    """True for a page full of figures, or one whose text layer cannot be read."""
    text = page.text
    figures = len(re.findall(r"\d[\d,]*\.\d\d?\b|\d{1,3}(?:[,.]\d{2,3})+", text))
    words = len(re.findall(r"[A-Za-z]{3,}", text))
    common = len(re.findall(
        r"(?i)\b(?:the|and|of|for|company|results|profit|income|total|expenses|ended|limited)\b", text))
    return len(page.words) < 40 or figures >= 40 or common < words * 0.05


# ---------------------------------------------------------------- numbers

_LOOKALIKE = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "S": "5", "B": "8"})
_NUMBERISH = re.compile(r"^[*#(\[{]?[-–−~]?[(\[]?\d[\d.,' ]*[)\]}]?%?$")


@dataclass
class Cell:
    words: list[Word]
    raw: str
    value: Decimal | None  # None for a dash
    decimals: int = 0

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)


def loose_number(text: str) -> tuple[Decimal | None, int] | None:
    """Read a printed amount, allowing for the usual slips of a scan.

    A comma read as a point ("1.23.456") and a lost bracket ("(1,272") are both
    accepted, because the checks on the whole table catch a wrong reading.
    """
    raw = re.sub(r"^(?:₹|Rs\.?|[`'’‘*#]+)|[*#^@$'’‘`~;:|]+$", "", text.strip()).strip()
    if raw in {"-", "–", "—", "−", "--", "_", "- -"} or re.fullmatch(r"(?i)nil|n\.?a\.?", raw):
        return None, 0
    if re.fullmatch(r"\D?\d{1,2}[./-]\d{1,2}[./-](?:20)?\d\d\D?", raw):
        return None  # a date
    digits = sum(c.isdigit() for c in raw)
    if digits and digits >= len(re.sub(r"[\W_]", "", raw)) * 0.6:
        raw = raw.translate(_LOOKALIKE)
    if not digits or not _NUMBERISH.match(raw):
        return None
    if re.search(r"\d,\d{1,2},$", raw):
        return None, 0  # "4,68," is only the beginning of a number
    negative = raw[0] in "([{-–−" or raw.rstrip("%")[-1] in ")]}"
    parts = re.findall(r"\d+", raw)
    marks = re.findall(r"[.,' ]+(?=\d)", raw.lstrip("([{-–−~"))
    decimals = 0
    if len(parts) > 1 and (len(parts[-1]) != 3 or marks[-1].strip() == "." and not any(
            m.strip() == "." for m in marks[:-1]) and len(parts) == 2 and len(parts[-1]) != 3):
        if len(parts[-1]) in (1, 2) or marks[-1].strip() == ".":
            decimals = len(parts[-1])
    whole = "".join(parts)
    value = Decimal(whole).scaleb(-decimals) if decimals else Decimal(whole)
    return (-value if negative else value), decimals


# ---------------------------------------------------------------- rows


@dataclass
class Row:
    line: Line
    label: str
    cells: list[Cell]
    before: str = ""  # wording on the lines above that have no figures
    values: list[Cell | None] = field(default_factory=list)  # one place for each column
    page: PageText | None = None  # set when the row stands on the page after the table


_ROW_NUMBER = re.compile(r"^\(?(?:[ivxIVX]{1,5}|[a-zA-Z]|\d{1,2})\)?[.)]?$")


def _join_split(words: list[Word]) -> list[Word]:
    """Join a figure that a scan broke in two, such as "7,403" ".93" or "(", "45)"."""
    joined: list[Word] = []
    for word in words:
        last = joined[-1] if joined else None
        gap = word.x0 - last.x1 if last else 99.0
        # Some fonts print "18,386" as two words that touch: "1" and "8,386".
        touching = last and gap < word.height * 0.12 and re.search(r"\d$", last.text) and re.match(
            r"[\d.,]", word.text) and loose_number(last.text + word.text)
        near = last and gap < word.height * 0.35 and (
            re.fullmatch(r"[(\[]?[\d,]*\d[.,]?", last.text) and re.fullmatch(r"[.,]\d+[)\]]?", word.text)
            or last.text in "([-" and re.match(r"\d", word.text)
            or re.fullmatch(r"[)\]]", word.text) and re.search(r"\d$", last.text))
        if touching or near:
            joined[-1] = Word(last.text + word.text, last.x0, min(last.top, word.top), word.x1,
                              max(last.bottom, word.bottom), min(last.confidence, word.confidence))
        else:
            joined.append(word)
    return joined


_WORD = re.compile(r"[A-Za-z]{3}")


def _label_in_middle(lines: list[list[Word]]) -> bool:
    """True when some columns stand to the left of the row labels, as Nestle and HUL print them."""
    def leading(words: list[Word]) -> int:
        first = next((i for i, w in enumerate(words) if _WORD.search(w.text)), 0)
        return sum(loose_number(w.text) is not None and any(c.isdigit() for c in w.text) for w in words[:first])

    return sum(leading(words) >= 2 for words in lines) >= 8


def read_rows(page: PageText, lines: list[Line] | None = None) -> list[Row]:
    rows: list[Row] = []
    waiting: list[str] = []
    lines = lines or group_lines(page.words)
    split = [_join_split(line.words) for line in lines]
    middle = _label_in_middle(split)
    for line, words in zip(lines, split, strict=True):
        start = 0
        cells: list[Cell] = []
        if middle:
            start = next((i for i, w in enumerate(words) if re.search(r"[A-Za-z]{2}", w.text)), 0)
            cells = [_cell(w) for w in words[:start] if loose_number(w.text)]
        right: list[Cell] = []
        end = len(words)
        for i in range(len(words) - 1, start - 1, -1):  # figures stand at the right, so read backwards
            if loose_number(words[i].text) is None:
                if right and _WORD.search(words[i].text):
                    break
                continue
            right.append(_cell(words[i]))
            end = i
        right.reverse()
        while right and not middle and right[0].x0 < page.left + page.width * 0.12:
            right.pop(0)  # the number of the row, not a figure
        if right:
            end = next(i for i, w in enumerate(words) if w is right[0].words[0])
        cells += right
        label = " ".join(w.text for w in words[start:end]) if cells else line.text
        if len(cells) >= 2:
            rows.append(Row(line, label, cells, " ".join(waiting[-3:])))
            waiting = []
        else:
            waiting.append(line.text)
    _drop_row_numbers(rows)
    return rows


def _drop_row_numbers(rows: list[Row]) -> None:
    """Remove numbers that stand between the labels and the figures.

    ITC and others print 1, 2, 3 ... there. In "Total income (1 + 2)" the parts of
    the formula can look like figures too, so a row with too many cells loses them.
    """
    numbered = [r for r in rows if len(r.cells) >= 3 and re.fullmatch(r"\d{1,2}", r.cells[0].raw)]
    counts = [int(r.cells[0].raw) for r in numbered]
    rising = sum(0 < b - a <= 3 for a, b in zip(counts, counts[1:], strict=False))
    if len(counts) >= 5 and rising >= (len(counts) - 1) * 0.8:
        for row in numbered:
            row.cells.pop(0)
    usual = Counter(len(r.cells) for r in rows if len(r.cells) >= 3).most_common(1)
    for row in rows:
        while usual and len(row.cells) > usual[0][0] and re.fullmatch(r"\W*\d{1,2}\W*", row.cells[0].raw):
            row.cells.pop(0)


def _cell(word: Word) -> Cell:
    value, decimals = loose_number(word.text) or (None, 0)
    return Cell([word], word.text, value, decimals)


# ---------------------------------------------------------------- what each row is

_SAME = str.maketrans({"0": "o", "1": "l", "i": "l", "|": "l", "!": "l", "5": "s", "8": "b", "j": "l"})


def skeleton(text: str) -> str:
    """Letters only, with the characters that a scan confuses made equal."""
    text = re.sub(r"(?i)\bpr[ao]f[ilt1]t\b", "profit", re.sub(r"(?i)\blass\b\]?", "loss)", text))
    text = plain_label(text.replace("&", " and "))
    text = re.sub(r"^\W*(?:(?:[ivxl]{1,5}|[a-z]|\d{1,2})[.)\]:]+\s*|\d{1,2}\s+|[ivx]{1,5}\s+)+", "",
                  text.strip(), flags=re.I)
    bones = re.sub(r"[^a-z]", "", text.lower().translate(_SAME))
    return re.sub(r"npas(?!s)|nonperformlngassets?", "npa", bones)


_LABELS: dict[str, list[str]] = {
    "revenue_from_operations": [
        "revenue from operations", "total revenue from operations", "revenue from operations net",
        "revenue from operations gross", "income from operations", "total income from operations",
        "total revenue from operations net", "total income from operations net", "gross revenue from operations",
        "revenue from operation net of reversal and taxes"],
    "other_income": ["other income", "other income net", "other income including other gains",
                     "other income net of expenses"],
    "total_income": ["total income", "total revenue", "total income net", "total revenue income"],
    "total_expenses": ["total expenses", "total expenditure", "total expense", "total expenses a to h"],
    "finance_costs": ["finance costs", "finance cost", "interest and finance charges", "finance charges"],
    "depreciation": [
        "depreciation and amortisation expense", "depreciation and amortization expense",
        "depreciation amortisation and impairment", "depreciation and amortisation expenses",
        "depreciation amortization and impairment expense", "depreciation amortisation and impairment expense",
        "depreciation and amortisation", "depreciation", "depreciation depletion and amortisation expense",
        "depreciation amortisation and depletion expense", "depreciation and impairment",
        "depreciation amortisation and impairment expenses"],
    "profit_before_tax": [
        "profit before tax", "profit before taxes", "net profit before tax", "profit before tax for the period",
        "profit from ordinary activities before tax", "profit before income tax", "total profit before tax"],
    "tax_expense": ["total tax expense", "total tax expenses", "total tax", "tax expense", "tax expenses",
                    "income tax expense", "total income tax expense", "provision for taxation"],
    "profit_for_year": [
        "profit for the period", "net profit for the period", "profit after tax", "net profit after tax",
        "profit for the period year", "net profit for the period year", "profit for the quarter",
        "profit for the period after tax", "profit after tax for the period", "net profit after taxes",
        "profit for the quarter year", "profit for the quarter period", "net profit",
        "profit for the period from continuing and discontinued operations", "profit after tax pat",
        "profit after tax and extraordinary items", "net profit after tax and extraordinary items",
        "net profit for the period after tax", "profit for the year period", "profit for the year",
        "net profit after tax for the period year from total operations"],
    "bank_interest_earned": ["interest earned", "interest earned a b c d", "total interest earned",
                             "interest income"],
    "bank_other_income": ["other income"],
    "bank_total_income": ["total income"],
    "bank_interest_expended": ["interest expended", "interest expenses", "interest expense"],
    "bank_operating_expenses": ["operating expenses", "operating expenses i ii", "total operating expenses"],
    "bank_total_expenditure": ["total expenditure excluding provisions and contingencies", "total expenditure",
                               "total expenditure excluding provisions"],
    "bank_provisions": [
        "provisions and contingencies", "provisions other than tax and contingencies",
        "provisions other than tax", "total provisions other than tax and contingencies",
        "provisions other than tax and contingencies net"],
    "profit_before_tax_bank": [
        "profit from ordinary activities before tax", "profit before tax",
        "net profit from ordinary activities before tax"],
    "bank_net_profit": [
        "net profit for the period", "net profit from ordinary activities after tax", "net profit",
        "net profit for the period year", "net profit for the quarter", "net profit after tax",
        "profit for the period", "profit from ordinary activities after tax", "net profit for the year period",
        "net profit for the period before share of profit of associates and minority interest"],
    "bank_net_profit_group": [
        "consolidated net profit", "net profit after minority interest", "consolidated profit for the period",
        "net profit after minority interest and share of profit of associates",
        "net profit attributable to the group", "consolidated net profit for the period",
        "profit attributable to the group", "net profit after minority interest and share in associates",
        "consolidated net profit of the group", "net profit after share of associates and minority interest"],
    "bank_gross_npa_pct": ["of gross npa", "gross npa", "gross npa ratio", "percentage of gross npa",
                           "of gross npa to gross advances", "gross npa to gross advances", "gross npa percentage"],
    "bank_net_npa_pct": ["of net npa", "net npa", "net npa ratio", "percentage of net npa",
                         "of net npa to net advances", "net npa to net advances", "net npa percentage"],
    "insurer_gross_premium": ["gross premium income", "gross premium"],
}
# Wordings that begin a longer label, used only when no row has one of the names above.
_BEGINS: dict[str, list[str]] = {
    "profit_before_tax": [
        "profit before tax", "net profit for the period before tax", "profit before share of profit and tax",
        "profit before exceptional items and tax", "profit before exceptional items share of net profit"],
    "profit_for_year": [
        "net profit after tax and share of profit", "profit after tax and share of profit",
        "profit for the period", "net profit for the period", "profit after tax", "net profit after tax"],
    "profit_before_tax_bank": ["profit from ordinary activities before tax", "profit before tax",
                               "net profit before tax"],
    "bank_net_profit": ["net profit from ordinary activities after tax", "net profit for the period",
                        "profit from ordinary activities after tax", "net profit after tax"],
    "bank_total_expenditure": ["total expenditure", "total expenses"],
    "bank_provisions": ["provisions and contingencies", "provisions other than tax"],
    "revenue_from_operations": ["revenue from operations", "total revenue from operations"],
    "finance_costs": ["finance costs"], "depreciation": ["depreciation"],
    "bank_net_profit_group": ["consolidated net profit", "net profit after minority interest"],
}
_KEYS = {key: [skeleton(label) for label in labels] for key, labels in _LABELS.items()}
_COMPANY = ("revenue_from_operations", "other_income", "total_income", "finance_costs", "depreciation",
            "total_expenses", "profit_before_tax", "tax_expense", "profit_for_year")
PROFILE_KEYS = {
    "industrial": _COMPANY, "nbfc": _COMPANY,
    "insurer": ("insurer_gross_premium", "total_income", "profit_before_tax", "profit_for_year"),
    "bank": ("bank_interest_earned", "bank_other_income", "bank_total_income", "bank_interest_expended",
             "bank_operating_expenses", "bank_total_expenditure", "bank_provisions", "profit_before_tax_bank",
             "bank_net_profit", "bank_net_profit_group", "bank_gross_npa_pct", "bank_net_npa_pct"),
}
_STORED_AS = {"profit_before_tax_bank": "bank_profit_before_tax"}
_PROFITS = ("profit_for_year", "bank_net_profit")
_WITH_MINORITY = "Net profit plus the minority shareholders' part"
_MINORITY = re.compile("[a-z]?(?:less|add)?(?:shareof)?(?:(?:net)?proflt(?:loss)?(?:of|attrlbutableto))?"
                       "(?:mlnorltylnterest|mlnorltyshareholder|noncontrolllnglnterest)")
# Filings leave provisions out of this total and annual reports do not, so the two must not be compared.
_NOT_KEPT = {"bank_total_expenditure"}
# Wording that changes the meaning of a row, so that a near match is not enough.
_CHANGES = [skeleton(w) for w in (
    "before exceptional", "discontinued", "comprehensive", "attributable", "segment", "share of", "associates",
    "minority", "non controlling", "per share", "excluding", "extraordinary")]


def _likeness(text: str, label: str) -> float:
    if text == label:
        return 1.0
    if not text or abs(len(text) - len(label)) > max(3, len(label) * 0.25):
        return 0.0
    if any((word in text) != (word in label) for word in _CHANGES):
        return 0.0
    return SequenceMatcher(None, text, label, autojunk=False).ratio()


_FORMULA_LETTERS = re.compile(r"[lvxabcdfgtos]{0,14}$")


def _begins(text: str, label: str) -> bool:
    return len(text) >= len(label) and SequenceMatcher(None, text[:len(label)], label, autojunk=False).ratio() >= 0.93


def name_row(row: Row, keys: tuple[str, ...], following: str = "") -> tuple[str, float] | None:
    """The metric that a row reports, and how sure the match is."""
    options = [(row.label, 1.0), (re.sub(r"[(\[{][^)\]}]*[)\]}]?", " ", row.label), 0.98)]
    if row.before and len(skeleton(row.label)) < 40:
        last = row.before.split("  ")[-1]
        options += [(f"{last} {row.label}", 0.97)]
        if len(skeleton(row.label)) < 4:
            options.append((last, 0.95))
    if following and len(skeleton(row.label)) < 40:
        options.append((f"{row.label} {following}", 0.96))
    best: tuple[str, float] | None = None
    for text, weight in options:
        bones = skeleton(text)
        for key in keys:
            for label in _KEYS[key]:
                score = _likeness(bones, label) * weight
                if score < 0.86 and _begins(bones, label) and _FORMULA_LETTERS.fullmatch(bones[len(label):]):
                    score = 0.9 * weight  # a formula such as "(III + IV)" follows the name
                if score >= 0.86 and (best is None or score > best[1]):
                    best = (key, score)
    if best and best[0] == "bank_provisions" and skeleton(row.before).endswith("excludlng"):
        return None  # "Total expenditure excluding" stands on the line above "provisions and contingencies"
    return best


def name_by_beginning(rows: list[Row], key: str) -> list[tuple[Row, float]]:
    """Rows whose long label starts with a known wording, such as "Profit before tax and share of ..."."""
    for label in (skeleton(text) for text in _BEGINS.get(key, [])):
        matches = []
        for row in rows:
            for text in (row.label, f"{row.before} {row.label}"):
                bones = skeleton(text)
                if _begins(bones, label) and not re.search("comprehenslve|dlscontlnued|attrlbutable", bones):
                    matches.append((row, 0.8))
                    break
        if matches:
            return matches
    return []


_EPS_HEAD = re.compile(r"earnlngs?.{0,12}(?:per|share)|eps")


# ---------------------------------------------------------------- the table


@dataclass
class Table:
    page: PageText
    rows: list[Row]
    rights: list[float]
    lefts: list[float]
    found: dict[str, list[tuple[Row, float]]]
    header: list[Line]

    @property
    def size(self) -> int:
        return len(self.rights)


def _columns(rows: list[Row]) -> tuple[list[float], list[float]]:
    counts = Counter(len(r.cells) for r in rows if len(r.cells) >= 3)
    if not counts:
        return [], []
    # The fullest common shape. A row with a lost figure has fewer, one with a stray mark has more.
    size = max((n for n in counts if counts[n] >= max(2, max(counts.values()) * 0.34)), default=0)
    full = [r for r in rows if len(r.cells) == size]
    if not size:
        return [], []
    rights = [median(r.cells[i].x1 for r in full) for i in range(size)]
    lefts = [min(r.cells[i].x0 for r in full) for i in range(size)]
    return rights, lefts


def _place(row: Row, rights: list[float]) -> list[Cell | None]:
    """Put the figures of a row under the columns."""
    if len(row.cells) == len(rights):
        return list(row.cells)
    gap = min((b - a for a, b in zip(rights, rights[1:], strict=False)), default=60.0)
    placed: list[Cell | None] = [None] * len(rights)
    for cell in row.cells:
        i = min(range(len(rights)), key=lambda c: abs(rights[c] - cell.x1))
        if abs(rights[i] - cell.x1) < gap * 0.45 and placed[i] is None:
            placed[i] = cell
    return placed


def _is_heading(row: Row) -> bool:
    """A row of years or dates above the figures, such as "Particulars 2026 2026 2025"."""
    return _dates_in(row.line.text) or all(
        c.value is not None and c.decimals == 0 and 2015 <= c.value <= 2099 for c in row.cells)


def find_tables(page: PageText, profile: str) -> list[Table]:
    """The results tables on this page. A notice in a newspaper prints two, one below the other."""
    lines = group_lines(page.words)
    rows = read_rows(page, lines)
    first = PROFILE_KEYS[profile][0]
    starts = [r.line.top for r in rows if (name := name_row(r, (first, "profit_for_year"))) and name[1] >= 0.95
              and name[0] == first and len(r.cells) >= 3]
    ends = [r.line.top for r in rows if (name := name_row(r, ("profit_for_year", "bank_net_profit")))]
    figures = [r.line.top for r in rows if len(r.cells) >= 3 and not _is_heading(r)]
    cuts = [-1e9]
    for a, b in zip(starts, starts[1:], strict=False):
        if any(a < end < b for end in ends):  # the first table reached its profit before the second one starts
            cuts.append(max(top for top in figures if top < b) + 1)
    tables = []
    for top, bottom in zip(cuts, [*cuts[1:], 1e9], strict=True):
        table = _find_table(page, profile, [r for r in rows if top <= r.line.top < bottom],
                            [n for n in lines if top <= n.top < bottom], 6 if len(cuts) == 1 else 3)
        if table:
            tables.append(table)
    return tables


def _find_table(page: PageText, profile: str, rows: list[Row], lines: list[Line], least: int) -> Table | None:
    if len(rows) < least:
        return None
    keys = PROFILE_KEYS[profile]
    after = {id(a): b.text for a, b in zip(lines, lines[1:], strict=False)}
    found: dict[str, list[tuple[Row, float]]] = {}
    for row in rows:
        follow = after.get(id(row.line), "")
        if len(re.findall(r"\d", follow)) > 3:
            follow = ""
        if match := name_row(row, keys, follow):
            found.setdefault(match[0], []).append((row, match[1]))
    if profile == "insurer":
        _add_premiums(rows, found)
    if len(found) >= 3:
        taken = {id(row) for matches in found.values() for row, _ in matches}
        for key in keys:
            if key not in found and (matches := name_by_beginning([r for r in rows if id(r) not in taken], key)):
                found[key] = matches
    for key in ("bank_gross_npa_pct", "bank_net_npa_pct"):  # the amount in rupees has almost the same label
        matches = [(row, score) for row, score in found.get(key, []) if all(
            c.value is None or 0 <= c.value < 60 for c in row.cells)]
        if key in found and not matches:
            del found[key]
        elif matches:
            found[key] = matches
    core = [k for k in found if k not in ("other_income", "bank_other_income", "finance_costs", "depreciation",
                                          "tax_expense", "bank_gross_npa_pct", "bank_net_npa_pct")]
    if len(core) < (1 if "insurer_gross_premium" in found else 2):
        return None
    named = [row for matches in found.values() for row, _ in matches]
    rights, lefts = _columns(named if len(named) >= 4 else rows)
    if len(rights) < 3:
        return None
    for row in rows:
        row.values = _place(row, rights)
    top = min(r.line.top for r in named)
    first = top  # the first row of figures: go up from the first known row until the headings begin
    for row in reversed([r for r in rows if r.line.top < top and len(r.cells) >= len(rights) * 0.7]):
        if _is_heading(row) or first - row.line.top > 6 * row.line.height:
            break
        first = row.line.top
    header = [line for line in lines if line.top < first - 1]
    _add_shares(rows, found)
    return Table(page, rows, rights, lefts, found, header)


_PREMIUMS = [skeleton(f"{kind} premium") for kind in ("first year", "renewal", "single")]


def _add_premiums(rows: list[Row], found: dict[str, list[tuple[Row, float]]]) -> None:
    """Life insurers print the gross premium in three parts, with no total."""
    for a, b, c in zip(rows, rows[1:], rows[2:], strict=False):
        parts = (a, b, c)
        if any(not skeleton(row.label).endswith(name) for row, name in zip(parts, _PREMIUMS, strict=True)):
            continue
        size = len(a.cells)
        if size >= 3 and len(b.cells) == len(c.cells) == size and all(x.value for row in parts for x in row.cells):
            cells = [Cell(together[0].words, " + ".join(x.raw for x in together), sum(x.value for x in together),
                          max(x.decimals for x in together))
                     for together in zip(*(row.cells for row in parts), strict=True)]
            total = Row(a.line, "Gross premium income: first year + renewal + single premium", cells)
            rows.insert(rows.index(a), total)
            found["insurer_gross_premium"] = [(total, 1.0)]
        return  # the same three names come again under commission


def _add_shares(rows: list[Row], found: dict[str, list[tuple[Row, float]]]) -> None:
    """Earnings per share: a heading, then rows that say only "Basic" and "Diluted"."""
    near = 99
    for row in rows:
        text = skeleton(row.label)
        above = skeleton(row.before)
        near = 0 if _EPS_HEAD.search(text) or _EPS_HEAD.search(above) else near + 1
        if near > 5 or any(word in text for word in ("welghted", "numberof", "dlscontlnued")):
            continue
        both = text if re.search("baslc|dlluted", text) else above[-90:]
        if "baslc" in both:
            found.setdefault("eps_basic", []).append((row, 1.0))
        elif "dlluted" in both:
            found.setdefault("eps_diluted", []).append((row, 1.0))
        elif near == 0 and (not text or _EPS_HEAD.search(text)):  # one row for both, or a row without a name
            found.setdefault("eps_basic", []).append((row, 0.9))


_LAST_ROWS = ("eps_basic", "eps_diluted", "bank_gross_npa_pct", "bank_net_npa_pct")


def add_next_page(table: Table, page: PageText, profile: str) -> None:
    """A long table can go on overleaf, or a few pages on, where only its last rows stand."""
    rows = [row for row in read_rows(page) if len(row.cells) == table.size]
    found: dict[str, list[tuple[Row, float]]] = {}
    for row in rows:
        row.values, row.page = list(row.cells), page
        match = name_row(row, tuple(k for k in PROFILE_KEYS[profile] if k in _LAST_ROWS))
        if match and all(c.value is None or 0 <= c.value < 60 for c in row.cells):
            found.setdefault(match[0], []).append((row, match[1]))
    _add_shares(rows, found)
    for key, matches in found.items():
        table.found.setdefault(key, matches)


# ---------------------------------------------------------------- which period is each column



def _dates_in(text: str) -> bool:
    return bool(re.search(r"(?i)\b(?:mar|jun|sep|dec)[a-z]*\b.{0,8}20\d\d|\d\d[./-]\d\d[./-](?:20)?\d\d", text))


_DATE_LOOKALIKE = str.maketrans({"o": "0", "l": "1", "i": "1", "|": "1", "!": "1"})


def _hints(table: Table) -> list[tuple[set[int], set[int], set[int]]]:
    """(months, years, lengths) named above each column."""
    middles = [(a + b) / 2 for a, b in zip(table.lefts, table.rights, strict=True)]
    edges = [table.lefts[0] - 30, *((a + b) / 2 for a, b in zip(middles, middles[1:], strict=False)), 1e9]
    result = []
    for i in range(table.size):
        months: set[int] = set()
        years: set[int] = set()
        for line in table.header:
            for word in line.words:
                if not edges[i] <= (word.x0 + word.x1) / 2 < edges[i + 1]:
                    continue
                text = word.text.lower()
                if m := re.search(r"(\d{1,2})[./-](\d{1,2})[./-](20\d\d|\d\d)\b", text.translate(_DATE_LOOKALIKE)):
                    months.add(int(m[2]))
                    years.add(int(m[3]) % 100)
                else:
                    if m := re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text):
                        months.add(_MONTH[m[1]])
                    if m := re.search(r"(?:20|['’`-])(\d\d)(?!\d)", text):
                        years.add(int(m[1]))
        for row in table.rows[:4]:  # "March" and "31, 2026" can stand on two lines, and the second looks like numbers
            years |= {int(m[1]) for c in [row.values[i]] if c and not _WORD.search(row.label)
                      and (m := re.fullmatch(r"(?:\d{1,2}(?:st|nd|rd|th)?[,.]?\s?)?20(\d\d)[,.]?", c.raw.strip()))}
        result.append((months, {y for y in years if 15 <= y <= 50}, set()))
    return result


def _adds_up(a: Decimal, b: Decimal, total: Decimal, step: Decimal) -> bool:
    return abs(a + b - total) <= step * 2


def _one_slip(cell: Cell, fitting: Decimal) -> bool:
    """Could one slip of the scan have turned the number that fits into the one that was read?

    A lost decimal point, lost decimals, or one digit that is missing, wrong or too many.
    """
    read, right = (re.sub(r"\D", "", text).lstrip("0") for text in (cell.raw, str(abs(fitting))))
    if cell.value == fitting or not read or not right:
        return False
    if read == right or len(right) - len(read) == 2 and len(read) >= 2 and right.startswith(read):
        return True
    if len(read) == len(right):
        return len(read) >= 2 and sum(x != y for x, y in zip(read, right, strict=True)) == 1
    long, short = sorted((read, right), key=len, reverse=True)
    return len(short) >= 2 and len(long) - len(short) == 1 and any(
        long[:i] + long[i + 1:] == short for i in range(len(long)))


def _step(cells: list[Cell | None]) -> Decimal:
    decimals = max((c.decimals for c in cells if c), default=0)
    return Decimal(1).scaleb(-decimals)


def _money_rows(table: Table) -> list[Row]:
    return [row for key, matches in table.found.items() if not key.startswith("eps") and not key.endswith("pct")
            for row, _ in matches]


def _score(table: Table, columns: list[int], layout: tuple[str, ...], quarter: date,
           hints: list, known: dict[str, list[Decimal]]) -> tuple[float, int, int]:
    """How well a layout explains the headings and the arithmetic."""
    periods = periods_of(quarter)
    said = 0.0
    for column, name in zip(columns, layout, strict=True):
        end, _ = periods[name]
        months, years, _ = hints[column]
        said += (0.5 if end.month in months else -0.5 if months else 0)
        said += (0.5 if end.year % 100 in years else -0.5 if years else 0)
    right = wrong = 0
    place = {name: column for column, name in zip(columns, layout, strict=True)}
    if quarter.month == 9 and {"now", "before", "so_far"} <= set(place):
        for row in _money_rows(table):
            cells = [row.values[place[n]] for n in ("now", "before", "so_far")]
            if all(c and c.value is not None and c.value for c in cells):
                ok = _adds_up(cells[0].value, cells[1].value, cells[2].value, _step(row.values))
                right, wrong = right + ok, wrong + (not ok)
    year = annual_column(place, quarter)
    if year and known:
        for key, values in known.items():
            for row, _ in table.found.get(key, []):
                cell = row.values[place[year]]
                if cell and cell.value and any(
                        abs(abs(cell.value / value) - unit) <= unit * Decimal("0.004")
                        for value in values if value for unit in (1, 10, 100)):
                    right += 1
    return said + 1.2 * right - 0.8 * wrong, right, wrong


def assign_columns(table: Table, quarter: date, known: dict[str, dict[str, Decimal]]
                   ) -> list[tuple[str | None, dict[str, int], bool]]:
    """Split the table into one or two sets of columns, and name each column.

    Returns (scope printed above the set, {period name: column}, confirmed) for each set.
    """
    hints = _hints(table)
    size = table.size
    groups = [list(range(size))]
    if size >= 7:
        half = size // 2
        places = [w for line in table.header for w in line.words
                  if re.search(r"(?i)consol|stand.?alone", w.text)]
        split = half
        if size % 2 and len(places) >= 2:
            right = max(places, key=lambda w: w.x0)
            split = min((half, half + 1), key=lambda n: abs(table.lefts[n] - right.x0 + 40))
        groups = [list(range(split)), list(range(split, size))]
    result = []
    for columns in groups:
        options = [layout for layout in layouts(quarter) if len(layout) == len(columns)]
        facts: dict[str, list[Decimal]] = {}
        for figures in known.values():
            for key, value in figures.items():
                facts.setdefault(key, []).append(value)
        if not options:
            continue
        ranked = sorted(((*_score(table, columns, layout, quarter, hints, facts), -i, layout)
                         for i, layout in enumerate(options)), key=lambda r: (r[0], r[3]), reverse=True)
        total, right, wrong, _, layout = ranked[0]
        said = total - 1.2 * right + 0.8 * wrong
        named = [months for months, _, _ in (hints[c] for c in columns) if months]
        # Months alone tell the columns apart when another quarter's month stands among them.
        months_fit = len(named) == len(columns) and len(set.union(*named)) > 1 and said >= len(columns) * 0.5
        sure = right >= 2 and right > wrong or said >= len(columns) * 0.55 or months_fit
        result.append((_scope_above(table, columns, len(groups) > 1),
                       {name: column for column, name in zip(columns, layout, strict=True)}, sure))
    return result


def _scope_above(table: Table, columns: list[int], split: bool) -> str | None:
    said = Counter()
    left = table.lefts[columns[0]] - 40 if split and columns[0] else -1e9
    right = table.rights[columns[-1]] + 10 if split and columns[-1] < table.size - 1 else 1e9
    for line in table.header:
        for word in line.words:
            if left <= (word.x0 + word.x1) / 2 <= right:
                text = compact(word.text)
                if "consolidat" in text and "unconsolidat" not in text:
                    said[CONSOLIDATED] += 1
                elif "standalone" in text or "unconsolidat" in text or "standaione" in text:
                    said[STANDALONE] += 1
    joined = compact(" ".join(line.text for line in table.header))
    if not said and not split:
        if "consolidated" in joined:
            said[CONSOLIDATED] += 1
        elif "standalone" in joined:
            said[STANDALONE] += 1
    return next(iter(said)) if len(said) == 1 else None


# ---------------------------------------------------------------- facts


def _choose(key: str, matches: list[tuple[Row, float]], table: Table) -> Row:
    """One row for each metric, when several rows carry a similar label."""
    if key in _PROFITS:
        # Continuing operations come first and the total last, all above other comprehensive income.
        limit = _end_of_profit(table)
        above = [m for m in matches if m[0].line.top < limit] or matches
        best = max(score for _, score in above)
        last = [row for row, score in above if score >= best - 0.05][-1]
        return _with_minority(last, table, limit)
    if len(matches) == 1:
        return matches[0][0]
    if key == "revenue_from_operations":
        others = [row for row, _ in table.found.get("other_income", [])]
        # "Total income from operations" can be the name of the total that includes other income.
        totals = [row for row, _ in table.found.get("total_income", [])] or [matches[-1][0]]
        if others and totals:
            for row, _ in matches:
                if _row_adds(row, others[0], totals[0]) >= 0.5:
                    return row
        return matches[-1][0]
    best = max(score for _, score in matches)
    equal = [row for row, score in matches if score == best]
    return next((row for row in equal if "exceptlonal" not in skeleton(f"{_begun(row)} {row.label}")), equal[0])


def _end_of_profit(table: Table) -> float:
    return next((r.line.top for r in table.rows if "comprehenslve" in skeleton(r.label + r.before)), 1e9)


def _with_minority(chosen: Row, table: Table, limit: float) -> Row:
    """The profit of a group with the part of its minority shareholders, as annual reports state it.

    Banks often print the profit left after that part as the last line. Other
    companies share the profit out between the owners and the minority below it.
    """
    rows = [row for row in table.rows if row.line.top < limit]
    named = [row for key in (*_PROFITS, "bank_net_profit_group") for row, _ in table.found.get(key, [])]
    for i, minority in enumerate(rows):
        if not _is_minority(minority):
            continue
        owners = rows[i - 1] if i else None
        if owners and re.search(r"owner|holder", skeleton(owners.label)):
            total = _sum_of_rows(owners, minority, "")
            return next((row for row in rows[max(0, i - 6):i - 1] if _same_values(row, total)), chosen)
        after = [row for row in rows[i + 1:i + 5] if any(row is other for other in named)]
        if after:
            before = [row for row in rows[max(0, i - 6):i] if any(row is other for other in named)]
            return before[-1] if before else _sum_of_rows(after[-1], minority, _WITH_MINORITY)
    return chosen


def _begun(row: Row) -> str:
    """The line above, on which a long label can begin."""
    return row.before.split("  ")[-1]


def _is_minority(row: Row) -> bool:
    begun, rest = _begun(row), re.sub(r"^\W*\d{1,2}\W+", "", row.label)
    return bool(_MINORITY.match(skeleton(rest)) or not _MINORITY.match(skeleton(begun))
                and _MINORITY.match(skeleton(f"{begun} {rest}")))


def _fit_to_annual(chosen: dict[str, Row], table: Table, column: int, reference: dict[str, Decimal],
                   unit: str) -> None:
    """Take the profit line that the annual report also calls profit, when the usual choice is another one."""
    for key in _PROFITS:
        expected = reference.get(key)
        if key not in chosen or not expected:
            continue

        def fits(row: Row, expected: Decimal = expected) -> bool:
            cell = row.values[column]
            return bool(cell and cell.value and abs(to_crore(cell.value, unit) - expected) <= abs(expected) / 1000)

        if fits(chosen[key]):
            continue
        limit = _end_of_profit(table)
        rows = [row for row in table.rows if row.line.top < limit]
        named = [row for name in (key, "bank_net_profit_group") for row, _ in table.found.get(name, [])
                 if row.line.top < limit]
        sums = [_sum_of_rows(row, other, _WITH_MINORITY) for i, other in enumerate(rows) if _is_minority(other)
                for row in rows[i + 1:i + 5] if any(row is match for match in named)]
        chosen[key] = next((row for row in (*named, *sums) if fits(row)), chosen[key])


def _sum_of_rows(row: Row, other: Row, label: str) -> Row:
    values = [None if a is None or a.value is None else Cell(a.words, a.raw, a.value + (b.value or 0 if b else 0),
                                                            max(a.decimals, b.decimals if b else 0))
              for a, b in zip(row.values, other.values, strict=True)]
    return Row(row.line, label, row.cells, "", values)


def _same_values(row: Row, total: Row) -> bool:
    pairs = [(a.value, b.value) for a, b in zip(row.values, total.values, strict=True)
             if a and b and a.value is not None and b.value is not None]
    return len(pairs) >= 3 and sum(a == b for a, b in pairs) >= len(pairs) * 0.6


_REVENUE_LEFT = "Total income less other income"


def _add_revenue(chosen: dict[str, Row], profile: str) -> None:
    """Some companies list the parts of revenue without a total. Total income less other income gives it."""
    if profile not in ("industrial", "nbfc") or "revenue_from_operations" in chosen or not {
            "total_income", "other_income"} <= set(chosen):
        return
    total, other = chosen["total_income"], chosen["other_income"]
    values = [None if a is None or a.value is None else Cell(a.words, a.raw, a.value - (b.value or 0 if b else 0),
                                                            max(a.decimals, b.decimals if b else 0))
              for a, b in zip(total.values, other.values, strict=True)]
    chosen["revenue_from_operations"] = Row(total.line, _REVENUE_LEFT, total.cells, "", values)


def _row_adds(a: Row, b: Row, total: Row) -> float:
    checks = [(x.value, y.value or Decimal(0), z.value)
              for x, y, z in zip(a.values, b.values, total.values, strict=True)
              if x and y and z and x.value is not None and z.value is not None]
    step = _step([*a.values, *total.values])
    return sum(_adds_up(x, y, z, step) for x, y, z in checks) / len(checks) if checks else 0.0


def _unit_of(table: Table, pages: list[PageText], proven: set[str]) -> str | None:
    for text in (" ".join(line.text for line in table.header), table.page.text):
        if unit := detect_unit(re.sub(r"(?i)crore\s*=|face value.{0,40}", " ", text)):
            return unit
    if len(proven) == 1:  # the annual report settled it for another table of this filing
        return next(iter(proven))
    near = [detect_unit(p.text) for p in pages if abs(p.index - table.page.index) <= 2]
    stated = {u for u in near if u}
    return stated.pop() if len(stated) == 1 else None


def _unit_from_known(table: Table, chosen: dict[str, Row], place: dict[str, int],
                     known: dict[str, Decimal], quarter: date) -> str | None:
    """Use the annual report to tell crore from lakh when the page does not say."""
    year = annual_column(place, quarter)
    if not year:
        return None
    votes = Counter()
    for key, value in known.items():
        cell = chosen[key].values[place[year]] if key in chosen else None
        if cell and cell.value and value:
            ratio = abs(cell.value / value)
            for unit, factor in (("crore", 1), ("million", 10), ("lakh", 100)):
                if abs(ratio - factor) <= Decimal("0.004") * factor:
                    votes[unit] += 1
    return votes.most_common(1)[0][0] if votes else None


def read_results(pages: list[PageText], profile: str, quarter: date,
                 known: dict[str, dict[str, Decimal]] | None = None) -> list[FactCandidate]:
    """Every figure of the results tables in one filing.

    `known` holds the figures of the last full year from the annual report, by
    scope and metric, in crore. They are only used to check what was read.
    """
    known = known or {}
    facts: list[list[FactCandidate]] = []  # one list for each table
    last_scope: str | None = None
    by_page = [find_tables(page, profile) for page in pages]
    for i, tables in enumerate(by_page):
        for later in range(i + 1, min(i + 4, len(pages))):
            if not tables or by_page[later] or "eps_basic" in tables[-1].found:
                break
            add_next_page(tables[-1], pages[later], profile)
    everything = [table for tables in by_page for table in tables]
    proven = {unit for table in everything for scope, place, _ in assign_columns(table, quarter, known)
              for values in ([known[scope]] if scope in known else known.values())
              if (unit := _unit_from_known(
                  table, {k: _choose(k, m, table) for k, m in table.found.items()}, place, values, quarter))}
    for table in everything:
        for scope, place, sure in assign_columns(table, quarter, known):
            chosen = {key: _choose(key, matches, table) for key, matches in table.found.items()}
            _add_revenue(chosen, profile)
            scope, basis = _settle_scope(scope, chosen, place, known, last_scope, table, quarter)
            last_scope = scope
            reference = known.get(scope, {})
            unit = _unit_from_known(table, chosen, place, reference, quarter) or _unit_of(table, pages, proven)
            year = annual_column(place, quarter)
            if unit and year:
                _fit_to_annual(chosen, table, place[year], reference, unit)
            facts.append(_facts_of(table, chosen, place, sure, scope, basis, unit, quarter, reference))
    return _best_of(facts)


def belongs_to_another(facts: list[FactCandidate], known: dict[str, dict[str, Decimal]]) -> bool:
    """True when no full-year figure is near the annual report. A subsidiary's filing looks just like this."""
    checked = close = 0
    for fact in facts:
        expected = [v[fact.metric_key] for scope, v in known.items() if v.get(fact.metric_key)
                    and fact.scope in (scope, UNKNOWN)]
        if fact.months == 12 and fact.value and expected and fact.unit == "crore":
            checked += 1
            close += any(abs(fact.value - e) <= abs(e) * Decimal("0.15") for e in expected)
    return checked >= 3 and not close


def _settle_scope(scope, chosen, place, known, last, table, quarter) -> tuple[str, str]:
    if scope:
        return scope, "stated"
    if year := annual_column(place, quarter):
        # The annual report prints different totals for the group and the company alone.
        hits = Counter()
        for name, values in known.items():
            for key, value in values.items():
                cell = chosen[key].values[place[year]] if key in chosen else None
                if cell and cell.value and value and any(
                        abs(abs(cell.value / value) - f) <= Decimal("0.0005") * f for f in (1, 10, 100)):
                    hits[name] += 1
        if hits and (len(hits) == 1 or hits.most_common(2)[0][1] > hits.most_common(2)[1][1]):
            return hits.most_common(1)[0][0], "inferred"
    whole = compact(table.page.text)
    named = {s for s, w in ((CONSOLIDATED, "consolidated"), (STANDALONE, "standalone")) if w in whole}
    if len(named) == 1:
        return named.pop(), "inferred"
    if last:
        return last, "inferred"
    return UNKNOWN, "unknown"


def _facts_of(table, chosen, place, sure, scope, basis, unit, quarter, reference) -> list[FactCandidate]:
    periods = periods_of(quarter)
    problems = _check_rows(chosen, place, quarter, reference, unit)
    result = []
    for key, row in chosen.items():
        if key in _NOT_KEPT:
            continue
        kind = "per_share" if key.startswith("eps") else "percent" if key.endswith("pct") else "crore"
        for name, column in place.items():
            cell = row.values[column]
            if cell is None or cell.value is None:
                continue
            if kind == "percent" and not 0 <= cell.value < 60:
                continue
            end, months = periods[name]
            notes = list(problems.get((key, name), []))
            if not sure:
                notes.append(UNSURE_COLUMNS)
            if kind == "crore" and unit is None:
                notes.append(NO_UNIT)
            value = to_crore(cell.value, unit) if kind == "crore" and unit else cell.value
            word, page = cell.words[0], row.page or table.page
            result.append(FactCandidate(
                metric_key=_STORED_AS.get(key, key), row_label=row.label.strip()[:200], heading="Quarterly results",
                statement="profit_loss", scope=scope, scope_basis=basis, period_end=end, months=months,
                currency="INR", original_unit=unit or "unknown" if kind == "crore" else kind, raw_text=cell.raw,
                raw_value=cell.value, value=value, unit=kind, decimals=cell.decimals, page_index=page.index,
                printed_page=page.printed, bbox=(cell.x0, word.top, cell.x1, word.bottom),
                label_x0=row.line.x0, method=page.method,
                confidence=min(w.confidence for w in cell.words), problems=notes))
    return result


def _check_rows(chosen: dict[str, Row], place: dict[str, int], quarter: date,
                reference: dict[str, Decimal], unit: str | None) -> dict[tuple[str, str], list[str]]:
    problems: dict[tuple[str, str], list[str]] = {}

    def value(key: str, name: str) -> Decimal | None:
        cell = chosen[key].values[place[name]] if key in chosen and name in place else None
        return cell.value if cell else None

    def note(key: str, name: str, text: str) -> None:
        problems.setdefault((key, name), []).append(text)

    profit = next((k for k in ("profit_for_year", "bank_net_profit") if k in chosen), None)
    sums = [("revenue_from_operations", "other_income", "total_income"),
            ("profit_for_year", "tax_expense", "profit_before_tax"),
            ("bank_net_profit", "tax_expense", "profit_before_tax_bank"),
            ("bank_interest_earned", "bank_other_income", "bank_total_income")]
    good: set[tuple[str, str]] = set()  # figures that agree with the rows around them
    parts = ("now", "before", "so_far")

    def halves(key: str) -> bool | None:
        """Do two quarters make the half year? None when the row cannot say."""
        if quarter.month != 9 or not set(parts) <= set(place) or key.startswith("eps") or key.endswith("pct"):
            return None
        x, y, z = (value(key, n) for n in parts)
        return None if None in (x, y, z) else _adds_up(x, y, z, _step(chosen[key].values))

    for a, b, total in sums:
        if a in chosen and chosen[a].label == _REVENUE_LEFT:
            continue  # it adds up because it was worked out that way
        for name in place:
            x, y, z = value(a, name), value(b, name), value(total, name)
            if x is None or z is None:
                continue
            step = _step([*chosen[a].values, *chosen[total].values])
            if _adds_up(x, y or Decimal(0), z, step):
                good |= {(a, name), (b, name), (total, name)}
            elif y is not None and b != "tax_expense":  # associates may stand between tax and profit
                cut = [key for key, fitting in ((a, z - y), (b, z - x), (total, x + y))
                       if _one_slip(chosen[key].values[place[name]], fitting)
                       and not (name in parts and halves(key))]
                for key in cut if len(cut) == 1 else (a, b, total):
                    note(key, name, NOT_TOTAL)
                if len(cut) == 1:
                    good |= {(key, name) for key in (a, b, total) if key != cut[0]}
    wrong_profit = _odd_one_out(profit, value) if profit else None
    for key in chosen:
        if (fits := halves(key)) is None:
            continue
        for name in parts:
            if fits:
                good.add((key, name))
                problems.pop((key, name), None)  # two sums that agree outweigh one row that does not
            elif (key, name) not in good and (key != profit or wrong_profit in (None, name)):
                note(key, name, NOT_ADDING)
    per_share: set[tuple[str, str]] = set()  # profits that fit their earnings per share
    misfits: Counter[str] = Counter()
    for key in ("eps_basic", "eps_diluted"):
        # Profit divided by earnings per share is the number of shares, which hardly moves in a year.
        pairs = {n: (value(profit, n), value(key, n)) for n in place} if profit and key in chosen else {}
        shares = {n: p / e for n, (p, e) in pairs.items() if p and e}
        usual = median(shares.values()) if len(shares) >= 3 else None
        if usual and sum(abs(s / usual - 1) <= Decimal("0.2") for s in shares.values()) < len(shares) * 0.6:
            continue  # a merger or a large one-time item, so nothing can be concluded
        for name, count in shares.items():
            if usual and name != wrong_profit and not Decimal("0.5") <= count / usual <= 2:
                note(key, name, NOT_PER_SHARE)
                misfits[name] += 1
            elif usual:
                per_share.add((profit, name))
    for name, count in misfits.items():
        if count == 2 and (profit, name) not in good:  # basic and diluted agree with each other, so the profit is wrong
            note(profit, name, NOT_PER_SHARE)
    for name in place:
        before_tax, tax, after = value("profit_before_tax", name), value("tax_expense", name), value(profit, name)
        # Associates and closed businesses explain a small gap, not half of the profit.
        if None not in (before_tax, tax, after) and (profit, name) not in good | per_share and abs(
                before_tax - tax - after) > abs(before_tax) / 2:
            note(profit, name, NOT_AFTER_TAX)
    if unit:
        for key in ("revenue_from_operations", "total_income", "bank_total_income"):
            expected = reference.get(key)
            for name in ("now", "before", "last_year"):
                found = value(key, name)
                if expected and found is not None and (key, name) not in good and not Decimal("0.06") <= to_crore(
                        found, unit) / expected <= Decimal("0.75"):
                    note(key, name, NOT_A_QUARTER)
                    if to_crore(found, unit) > expected * Decimal("0.75"):  # the whole column is another period
                        for other in chosen:
                            if other != key:
                                note(other, name, NOT_A_QUARTER)
    year = annual_column(place, quarter)
    if unit and year:
        for key, expected in reference.items():
            found = value(key, year)
            if found is not None and expected and (key, year) not in good and abs(
                    to_crore(found, unit) - expected) > abs(expected) * Decimal("0.15"):
                note(key, year, NOT_ANNUAL)
    return problems


def _odd_one_out(profit: str, value) -> str | None:
    """The one period whose profit does not fit its earnings per share, when the other two agree."""
    shares = {}
    for name in ("now", "before", "so_far"):
        amount, each = value(profit, name), value("eps_basic", name)
        if not amount or not each:
            return None
        shares[name] = amount / each
    for name in shares:
        a, b = (v for n, v in shares.items() if n != name)
        if abs(a - b) <= abs(b) * Decimal("0.05") and abs(shares[name] - b) > abs(b) * Decimal("0.2"):
            return name
    return None


def _best_of(tables: list[list[FactCandidate]]) -> list[FactCandidate]:
    """One figure for each metric, scope and period: a clean one, from the fullest table.

    A filing can repeat a few figures in a short table for newspapers. The statement itself has more rows, so
    more of its figures were checked against each other.
    """
    ordered = list(chain.from_iterable(sorted(tables, key=lambda t: -sum(not f.problems for f in t))))
    revenue = {(f.scope, f.period_end, f.months): f.value for f in reversed(ordered)
               if f.metric_key == "revenue_from_operations" and not f.problems}
    best: dict[tuple, FactCandidate] = {}
    for fact in ordered:
        period = (fact.scope, fact.period_end, fact.months)
        if fact.metric_key == "total_income" and not fact.problems and fact.value < revenue.get(period, fact.value):
            fact.problems.append(NOT_TOTAL)  # the total is always the larger one
        place = (fact.metric_key, *period)
        if place not in best or best[place].problems and not fact.problems:
            best[place] = fact
    return list(best.values())
