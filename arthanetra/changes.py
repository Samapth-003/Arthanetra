"""Compares a period with an earlier one: up, down or little changed.

A move of 2% or less counts as "little changed". The colour and the sign on the
screen come from `Change.direction`, so every page follows the same rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .db import Fact
from .extraction.results import shift

NEUTRAL = Decimal(2)  # percent, after rounding to one place as on the screen
UP, DOWN, FLAT = "up", "down", "flat"
SIGNS = {UP: "▲", DOWN: "▼", FLAT: "●"}

# Changes that no percentage can describe, with a place in a sorted column beyond the usual percentages.
WORDS_ONLY = {1_000_004.0: "Now a profit", 1_000_003.0: "No loss now", 1_000_002.0: "From zero",
              1_000_001.0: "Smaller loss", -1_000_000.0: "Loss about the same", -1_000_001.0: "Bigger loss",
              -1_000_002.0: "Now a loss"}

QUARTERS = {6: "Apr–Jun", 9: "Jul–Sep", 12: "Oct–Dec", 3: "Jan–Mar"}


def fiscal_year_end(end: date) -> int:
    """The year in which the fiscal year of this date ends. September 2026 lies in FY27."""
    return end.year + (end.month > 3)


def quarter_number(end: date) -> int:
    return {6: 1, 9: 2, 12: 3, 3: 4}[end.month]


def short_label(end: date, months: int) -> str:
    """"Q2 FY27 (Jul–Sep 2026)" or "FY26 (Apr 2025 – Mar 2026)"."""
    year = fiscal_year_end(end)
    if months == 3:
        return f"Q{quarter_number(end)} FY{year % 100:02d} ({QUARTERS[end.month]} {end.year})"
    return f"FY{year % 100:02d} (Apr {end.year - 1} – Mar {end.year})" if end.month == 3 else f"Year to {end:%b %Y}"


def tiny_label(end: date, months: int) -> str:
    year = fiscal_year_end(end)
    return f"Q{quarter_number(end)} FY{year % 100:02d}" if months == 3 else f"FY{year % 100:02d}"


@dataclass(frozen=True)
class Change:
    direction: str  # up | down | flat
    text: str  # "8.2%", "0.4 points" or "Now a loss"
    percent: Decimal | None  # None when a percentage has no meaning

    @property
    def sign(self) -> str:
        return SIGNS[self.direction]

    def __str__(self) -> str:
        return f"{self.sign} {self.text}"


def _one_place(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def change(before: Decimal | None, now: Decimal | None, unit: str = "crore") -> Change | None:
    """How `now` differs from `before`. None when either is missing or both are zero."""
    if before is None or now is None:
        return None
    if before <= 0 or now < 0:  # a percentage of a loss would mislead
        if before == now:
            return Change(FLAT, "0.0%", Decimal(0)) if before else None
        if before == 0:
            return Change(UP, "From zero", None) if now > 0 else Change(DOWN, "Now a loss", None)
        if before > 0:
            return Change(DOWN, "Now a loss", None)
        if now >= 0:
            return Change(UP, "Now a profit" if now else "No loss now", None)
        moved = 100 * (now - before) / abs(before)
        if abs(_one_place(moved)) <= NEUTRAL:
            return Change(FLAT, "Loss about the same", None)
        return Change(UP, "Smaller loss", None) if moved > 0 else Change(DOWN, "Bigger loss", None)
    percent = 100 * (now - before) / before
    direction = FLAT if abs(_one_place(percent)) <= NEUTRAL else UP if percent > 0 else DOWN
    if unit == "percent":  # a share such as 4.2% changes by points, not by percent
        points = (now - before).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return Change(direction, f"{points:+f} points", percent)
    shown = _one_place(percent)
    return Change(direction, f"{shown:+,f}%" if shown else "0.0%", percent)


# ---------------------------------------------------------------- one figure for each quarter


@dataclass
class Figure:
    """The value of one item in one period, and where it was printed."""

    value: Decimal
    unit: str
    facts: list[Fact] = field(default_factory=list)
    worked_out: str = ""  # how it was calculated, empty for a printed figure

    @property
    def fact(self) -> Fact | None:
        return self.facts[0] if self.facts else None


Table = dict[str, dict[date, Figure]]  # item -> last day of the period -> figure


def _order(fact: Fact, months: int) -> tuple:
    """Newest report first, because a later report restates earlier periods in the same way.

    For full years the annual report comes before the results filing.
    """
    report = fact.report
    annual = months == 12 and report.filing_type == "annual_report"
    return (not annual, -(report.period_end or date.min).toordinal(), -report.id)


def printed(facts: list[Fact], months: int) -> dict[str, dict[date, list[Fact]]]:
    """Printed figures of one length, by item and date, the best source first."""
    found: dict[str, dict[date, list[Fact]]] = {}
    for fact in sorted((f for f in facts if f.months == months and f.value is not None),
                       key=lambda f: _order(f, months)):
        found.setdefault(fact.metric_key, {}).setdefault(fact.period_end, []).append(fact)
    return found


def quarters(facts: list[Fact]) -> Table:
    """Every quarter that was printed, and those that follow from the totals.

    A filing for July to September prints that quarter and the half year, so the
    April to June quarter is the half year less the quarter.
    """
    table: Table = {key: {end: Figure(group[0].value, group[0].unit, [group[0]]) for end, group in ends.items()}
                    for key, ends in printed(facts, 3).items()}
    totals = {months: printed(facts, months) for months in (6, 9, 12)}
    for key in list(table):
        unit = next(iter(table[key].values())).unit
        if unit == "percent":
            continue
        for year_end in {shift(end, {6: 9, 9: 6, 12: 3, 3: 0}[end.month]) for end in table[key]}:
            _fill_year(table[key], {m: totals[m].get(key, {}) for m in totals}, year_end, unit)
    return table


def _drop_cut_number(row: dict[date, Figure], totals: dict[int, dict[date, list[Fact]]], ends: list[date]) -> bool:
    """Leave out a quarter whose first digit was lost, such as 7,292 for 17,292.

    The other three quarters and the full year say what it must be, and the
    digits that were read must be the end of that number.
    """
    if not totals[12].get(ends[3]) or not all(end in row for end in ends):
        return False
    values = [row[end].value for end in ends]
    gap = totals[12][ends[3]][0].value - sum(values)
    proven = max((n for n, months in ((2, 6), (3, 9)) if (group := totals[months].get(ends[n - 1]))
                  and abs(group[0].value - sum(values[:n])) <= abs(group[0].value) / 100), default=0)
    cut = [end for end, read in list(zip(ends, values, strict=True))[proven:]
           if 0 < read < read + gap and re.fullmatch(rf"[1-9]0*{int(read)}", str(int(read + gap)))]
    if len(cut) != 1 or row[cut[0]].worked_out:
        return False
    del row[cut[0]]
    return True


def _fill_year(row: dict[date, Figure], totals: dict[int, dict[date, list[Fact]]], year_end: date, unit: str) -> None:
    ends = [shift(year_end, -9), shift(year_end, -6), shift(year_end, -3), year_end]
    _work_out(row, totals, ends, unit)
    if _drop_cut_number(row, totals, ends):
        _work_out(row, totals, ends, unit)


def _work_out(row: dict[date, Figure], totals: dict[int, dict[date, list[Fact]]], ends: list[date], unit: str) -> None:
    sums: dict[int, tuple[Decimal, list[Fact]]] = {0: (Decimal(0), [])}
    for i, months in ((2, 6), (3, 9), (4, 12)):
        if group := totals[months].get(ends[i - 1]):
            sums[i] = (group[0].value, [group[0]])
    for _ in range(4):  # each pass can make the next step possible
        for i, end in enumerate(ends, 1):
            if end in row and i - 1 in sums and i not in sums:
                sums[i] = (sums[i - 1][0] + row[end].value, sums[i - 1][1] + row[end].facts)
            elif end in row and i in sums and i - 1 not in sums:
                sums[i - 1] = (sums[i][0] - row[end].value, sums[i][1] + row[end].facts)
            elif end not in row and i in sums and i - 1 in sums:
                used = [*sums[i][1], *sums[i - 1][1]]
                if _same_basis(used, totals[12].get(ends[3], [])):
                    row[end] = Figure(sums[i][0] - sums[i - 1][0], unit, used,
                                      "Worked out from the totals for the year so far")


def _same_basis(used: list[Fact], full_years: list[Fact]) -> bool:
    """Figures of two filings may be combined only if both filings print the same total for the year.

    After a merger they do not, and the difference between them would look like a quarter's result.
    """
    reports = {f.report_id for f in used}
    if len(reports) == 1:
        return True
    printed_by = {f.report_id: f.value for f in full_years if f.report_id in reports}
    spread = max(printed_by.values(), default=0) - min(printed_by.values(), default=0)
    return set(printed_by) == reports and spread <= abs(max(printed_by.values())) * Decimal("0.002")


def _whole_revenue_first(found: dict[str, dict[date, list[Fact]]]) -> None:
    """Prefer a report in which revenue and other income make up total income.

    Some annual reports print the income of a finance business on a line of its
    own below revenue, and the results filing for the same year adds it in.
    """
    def by_report(key: str, end: date) -> dict[int, Decimal]:
        return {f.report_id: f.value for f in found.get(key, {}).get(end, [])}

    for end, group in found.get("revenue_from_operations", {}).items():
        other, total = by_report("other_income", end), by_report("total_income", end)
        group.sort(key=lambda f: f.report_id not in total or abs(
            f.value + other.get(f.report_id, 0) - total[f.report_id]) > total[f.report_id] * Decimal("0.01"))


def years(facts: list[Fact]) -> Table:
    found = printed(facts, 12)
    _whole_revenue_first(found)
    for key, ends in printed(facts, 0).items():  # balance sheet items belong to a date
        found[key] = {end: group for end, group in ends.items() if end.month == 3}
    return {key: {end: Figure(group[0].value, group[0].unit, [group[0]]) for end, group in ends.items()}
            for key, ends in found.items() if ends}


def like_for_like(facts: list[Fact], table: Table, key: str, now: date, before: date, months: int
                  ) -> tuple[Figure | None, Figure | None]:
    """Two figures to compare, from one report when it prints both.

    Companies restate last year after a merger or a demerger. The figures inside
    one report always follow the same rules.
    """
    present, earlier = table.get(key, {}).get(now), table.get(key, {}).get(before)
    if present and present.fact and not present.worked_out:
        same = next((f for f in facts if f.metric_key == key and f.months in (months, 0) and f.period_end == before
                     and f.report_id == present.fact.report_id and f.value is not None), None)
        if same:
            earlier = Figure(same.value, same.unit, [same])
    return present, earlier


# ---------------------------------------------------------------- items worked out from two figures


def add_worked_out(table: Table) -> None:
    """Net margin for companies, and net interest income for banks."""
    revenue = table.get("revenue_from_operations", {})
    margin = {end: Figure(100 * p.value / revenue[end].value, "percent", [*p.facts, *revenue[end].facts],
                          "Net profit ÷ revenue") for end, p in table.get("profit_for_year", {}).items()
              if end in revenue and revenue[end].value > 0}
    if margin:
        table["net_margin"] = margin
    paid = table.get("bank_interest_expended", {})
    income = {end: Figure(e.value - paid[end].value, "crore", [*e.facts, *paid[end].facts],
                          "Interest earned less interest paid")
              for end, e in table.get("bank_interest_earned", {}).items() if end in paid}
    if income:
        table["bank_nii_calculated"] = income
