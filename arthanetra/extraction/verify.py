"""Checks that a document really is the report the person says it is."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .model import PageText


@dataclass
class IssuerCheck:
    confirmed: bool
    note: str
    mentions: dict[str, int]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[’'`]", "", text).replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _mostly_other_script(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return sum(c.isascii() for c in letters) < len(letters) * 0.6


def _legal_forms(name: str) -> list[str]:
    """Search phrases for a company. One-word names need 'Limited' after them,
    because words such as 'Trent' or 'ITC' also have ordinary meanings."""
    plain = _plain(re.sub(r"\(.*?\)", " ", name))
    plain = re.sub(r"^the ", "", plain)
    if len(plain.split()) == 1:
        return [f"{plain} limited", f"{plain} ltd", f"{plain} india limited"]
    return [plain]


def check_issuer(pages: list[PageText], symbol: str, companies: list[tuple[str, str]]) -> IssuerCheck:
    """Compare how often each catalogue company is named. `companies` = (symbol, name)."""
    text = f" {_plain(' '.join(p.text for p in pages))} "
    # A public bank's report can begin with a Hindi edition of the whole text.
    english = [p for p in pages if not _mostly_other_script(p.text)]
    first = {p.index: p.text for p in pages[:15] + english[:15]}
    opening = f" {_plain(' '.join(first.values()))} "
    forms = {other: _legal_forms(name) for other, name in companies}
    counts, early = {}, {}
    for other in forms:
        # "State Bank of India" contains "Bank of India": do not count it for both.
        longer = [f for o, fs in forms.items() if o != other for f in fs]
        longer += ["reserve bank of india", "central bank of india"]
        counts[other], early[other] = (
            sum(body.count(f" {form} ") - sum(body.count(f" {x} ") for x in longer
                                              if x != form and f" {form} " in f" {x} ")
                for form in forms[other])
            for body in (text, opening))
    mine = counts.pop(symbol)
    if symbol != "BSE":
        counts.pop("BSE", None)  # every exchange filing is addressed to BSE Limited
    rival = max(counts, key=lambda s: counts[s])
    mentions = {symbol: mine, rival: counts[rival]}
    names = dict(companies)
    if mine == 0:
        found = f" It mentions {names[rival]} instead." if counts[rival] else ""
        return IssuerCheck(False, f"{names[symbol]} is not named in this document.{found}", mentions)
    # A subsidiary can name its parent a little more often than itself, as HDFC Life does.
    if counts[rival] >= mine * 1.5 or counts[rival] >= mine and early[rival] > early[symbol]:
        return IssuerCheck(False, f"This looks like a report by {names[rival]}, "
                           f"not {names[symbol]}.", mentions)
    if early[symbol] == 0:
        return IssuerCheck(False, f"{names[symbol]} is not named in the opening pages.", mentions)
    return IssuerCheck(True, f"{names[symbol]} named {mine} times.", mentions)


def reporting_standard(pages: list[PageText]) -> str:
    text = " ".join(p.text for p in pages)
    counts = {
        "Ind AS": len(re.findall(r"\bInd\s?-?AS\b|Indian Accounting Standard", text)),
        "Indian GAAP (banking)": len(re.findall(r"Banking Regulation Act", text)) * 3,
        "IFRS": len(re.findall(r"\bIFRS\b", text)) // 2,
    }
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] else "Not stated"


def is_synthetic(pages: list[PageText]) -> bool:
    return any("SYNTHETIC TEST FIXTURE" in p.text.upper() for p in pages[:2])
