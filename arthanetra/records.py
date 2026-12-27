"""Reading validated figures: the only source for numeric answers and charts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .calculations import Calculation, add_up, net_margin
from .db import Company, Fact, Report
from .ingest import fy_label, rounding_allowance
from .metrics import metrics_for

TRUSTED = ("validated", "corrected")


@dataclass
class Point:
    """One metric for one period. `fact` is the figure as first reported."""

    metric_key: str
    scope: str
    months: int
    period_end: date
    fact: Fact
    others: list[Fact] = field(default_factory=list)  # different values in other reports

    @property
    def label(self) -> str:
        return period_label(self.period_end, self.months)

    @property
    def fiscal_year(self) -> int | None:
        return self.fact.fiscal_year


def period_label(end: date, months: int) -> str:
    if months == 0:
        return f"As at {end:%d %b %Y}"
    if months == 12 and end.month == 3:
        return fy_label(end.year)
    names = {3: "Quarter", 6: "Six months", 9: "Nine months", 12: "Year", 15: "Fifteen months"}
    return f"{names.get(months, f'{months} months')} to {end:%d %b %Y}"


def trusted_facts(session: Session, company: Company, metric_key: str | None = None,
                  scope: str | None = None) -> list[Fact]:
    statement = (
        select(Fact).join(Report).options(joinedload(Fact.report))
        .where(Fact.company_id == company.id, Report.company_id == company.id,
               Report.status.in_(("ready", "needs_review")), Report.superseded.is_(False),
               Fact.review_status.in_(TRUSTED), Fact.period_end.is_not(None), Fact.months >= 0))
    if metric_key:
        statement = statement.where(Fact.metric_key == metric_key)
    if scope:
        statement = statement.where(Fact.scope == scope)
    return list(session.scalars(statement.order_by(Fact.period_end, Fact.id)))


def all_trusted_facts(session: Session, metric_keys: set[str]) -> list[Fact]:
    """The same rule for every company at once, for the list of companies."""
    return list(session.scalars(
        select(Fact).join(Report).options(joinedload(Fact.report))
        .where(Report.status.in_(("ready", "needs_review")), Report.superseded.is_(False),
               Report.is_synthetic.is_(False), Fact.review_status.in_(TRUSTED), Fact.period_end.is_not(None),
               Fact.metric_key.in_(metric_keys))))


def series(facts: list[Fact], metric_key: str, scope: str, months: int) -> list[Point]:
    """One point per period, oldest first, with differing reports kept beside it."""
    groups: dict[date, list[Fact]] = {}
    for fact in facts:
        if (fact.metric_key, fact.scope, fact.months) == (metric_key, scope, months):
            groups.setdefault(fact.period_end, []).append(fact)
    points = []
    for end, group in sorted(groups.items()):
        # The report written for that period comes first, then the oldest other one.
        group.sort(key=lambda f: (f.value is None, f.is_comparative, f.report.period_end or end,
                                  f.review_status != "corrected", f.id))
        first = group[0]
        others = [f for f in group[1:] if f.value is not None and first.value is not None
                  and abs(f.value - first.value) > rounding_allowance(f, first)]
        points.append(Point(metric_key, scope, months, end, first, others))
    return points


def metric_months(metric_key: str, months: int) -> int:
    """Balance sheet items and ratios belong to a date, not a length of time."""
    from .metrics import BY_KEY

    metric = BY_KEY.get(metric_key)
    return 0 if metric and metric.statement in ("balance_sheet", "disclosure") else months


# Calculated metric -> (parts, signs). Kept apart from reported figures.
_CALCULATED_PARTS = {
    "total_liabilities_calculated": (("total_non_current_liabilities", "total_current_liabilities"), {}),
    "total_borrowings_calculated": (("borrowings_non_current", "borrowings_current"), {}),
    "bank_nii_calculated": (("bank_interest_earned", "bank_interest_expended"),
                            {"bank_interest_expended": -1}),
}


def calculate(facts: list[Fact], key: str, scope: str, months: int, end: date) -> Calculation | None:
    """Work out a derived metric from reported figures of one period."""
    from .metrics import metric_label

    def value_of(metric: str):
        points = [p for p in series(facts, metric, scope, metric_months(metric, months))
                  if p.period_end == end]
        return points[0].fact if points else None

    if key == "net_margin":
        profit, revenue = value_of("profit_for_year"), value_of("revenue_from_operations")
        result = net_margin(profit.value if profit else None, revenue.value if revenue else None)
        used = [profit, revenue]
    elif key in _CALCULATED_PARTS:
        parts, signs = _CALCULATED_PARTS[key]
        found = {p: value_of(p) for p in parts}
        result = add_up(metric_label(key),
                        {metric_label(p): f.value if f else None for p, f in found.items()},
                        {metric_label(p): s for p, s in signs.items()})
        used = list(found.values())
    else:
        return None
    result.fact_ids = [f.id for f in used if f]
    return result


def calculated_for(profile: str) -> list[str]:
    return {"industrial": ["net_margin", "total_liabilities_calculated", "total_borrowings_calculated"],
            "bank": ["bank_nii_calculated"]}.get(profile, ["total_liabilities_calculated"])


def metric_order(profile: str) -> list[str]:
    return [m.key for m in metrics_for(profile)]
