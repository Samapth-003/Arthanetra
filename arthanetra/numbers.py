"""Reading, converting and formatting numbers from Indian financial statements.

All arithmetic uses Decimal. A float cannot hold 0.1 exactly, which is
not acceptable when a figure has to match a published table.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

DASHES = {"-", "–", "—", "−", "--"}

# 1,62,990 | 162,990 | 462489,35,35 | 64.50 | (1,272) | -45 | 12.5%
_NUMBER = re.compile(r"^\(?[-–−]?\s?(\d{1,3}(?:,\d{2,3})+|\d+(?:,\d{2,3})*)(\.\d+)?\)?%?$")
_CURRENCY = re.compile(r"^(₹|Rs\.?|`|INR)\s*", re.IGNORECASE)
_FOOTNOTE = re.compile(r"[*#^@$]+$")


@dataclass(frozen=True)
class ParsedNumber:
    raw: str
    value: Decimal | None  # None when the cell holds a dash
    decimals: int = 0

    @property
    def is_dash(self) -> bool:
        return self.value is None


def parse_number(text: str) -> ParsedNumber | None:
    """Return the parsed cell, or None when the text is not a number.

    A dash is returned with value None: it means "nothing reported", and is
    deliberately never turned into zero.
    """
    raw = text.strip()
    cleaned = _FOOTNOTE.sub("", _CURRENCY.sub("", raw)).strip()
    if cleaned in DASHES:
        return ParsedNumber(raw, None)
    if not _NUMBER.match(cleaned):
        return None
    if cleaned.startswith("(") != cleaned.rstrip("%").endswith(")"):
        return None  # a lone bracket is a damaged cell, not a number
    negative = cleaned.startswith("(") or cleaned.lstrip("(")[:1] in DASHES
    digits = re.sub(r"[^\d.]", "", cleaned)
    decimals = len(digits.split(".")[1]) if "." in digits else 0
    value = Decimal(digits)
    return ParsedNumber(raw, -value if negative else value, decimals)


# How many of each unit make one crore (1 crore = 10,000,000 rupees).
UNITS_PER_CRORE = {
    "crore": Decimal(1),
    "million": Decimal(10),
    "lakh": Decimal(100),
    "thousand": Decimal(10_000),
    "rupee": Decimal(10_000_000),
}


def to_crore(value: Decimal, unit: str) -> Decimal:
    """Convert a rupee amount to crore. ₹ lakh / 100, ₹ million / 10."""
    if unit not in UNITS_PER_CRORE:
        raise ValueError(f"Cannot convert unit {unit!r} to crore")
    return value / UNITS_PER_CRORE[unit]


_UNIT_PATTERNS = [
    ("thousand", re.compile(r"000\W{0,3}s?\s*omitted|in\W{0,4}000|(?<![\d,.])['‘’`]\s?000\b|thousands?", re.I)),
    ("crore", re.compile(r"crore|\bcr\b\.?", re.I)),
    ("lakh", re.compile(r"\bla(?:kh|c)s?\b", re.I)),
    ("million", re.compile(r"\bmillions?\b|\bmn\b", re.I)),
]


def detect_unit(text: str) -> str | None:
    """Find the unit named in a caption such as '(₹ in lakhs)'."""
    for unit, pattern in _UNIT_PATTERNS:
        if pattern.search(text):
            return unit
    return None


def detect_currency(text: str, unit: str | None) -> str | None:
    if re.search(r"US\s?\$|\bUSD\b|\$", text):
        return "USD"
    if re.search(r"₹|`|\bRs\b\.?|\bINR\b|rupees?\b", text, re.I):
        return "INR"
    # Some fonts store the rupee sign as a stray letter, such as "(C in millions".
    if re.search(r"(?:\(|\bin )\s?[A-Z¢] (?:in )?(?:million|crore|lakh|thousand|['‘’`]?\s?000)", text):
        return "INR"
    # Crore and lakh are only used for rupee amounts in these reports.
    return "INR" if unit in {"crore", "lakh"} else None


def indian_group(value: Decimal, places: int = 0) -> str:
    """Format with Indian digit grouping: 162990 -> 1,62,990."""
    quantum = Decimal(1).scaleb(-places)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    sign = "-" if rounded < 0 else ""
    whole, _, fraction = f"{abs(rounded):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join([*groups, tail])
    return f"{sign}{text}.{fraction}" if fraction else f"{sign}{text}"


def format_value(value: Decimal | None, unit: str, currency: str = "INR") -> str:
    """Format a normalised value for display with its unit always visible."""
    if value is None:
        return "Not reported"
    symbol = "₹" if currency == "INR" else f"{currency} "
    if unit == "percent":
        return f"{value.normalize():f}%"
    if unit == "per_share":
        return f"{symbol}{indian_group(value, 2)} per share"
    places = 0 if value == value.to_integral_value() else 2
    sign = "-" if value < 0 else ""
    label = " crore" if unit == "crore" else f" {unit}"
    return f"{sign}{symbol}{indian_group(abs(value), places)}{label}"
