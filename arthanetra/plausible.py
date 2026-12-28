"""Checks that need more than one figure of a company: is each cost, tax and profit believable?

Reading a filing can go wrong in ways that its own sums do not show, such as a
lost decimal point in depreciation. The company's other periods do show it. A
figure that fails is held back, so the page has a dash instead of a wrong number.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .db import TRUSTED, Fact, Report
from .extraction.statements import FactCandidate

NEGATIVE = "A cost cannot be below zero."
OUT_OF_LINE = "Far from the usual size of this item for the company."
WRONG_BEFORE_TAX = "Income less costs, or net profit plus tax, gives another profit before tax."
CHANGED = "A figure in this row is far from the one in an earlier filing."
WRONG_TAX = "Does not fit the profit before and after tax."

# Items that move slowly. Other income, tax and provisions can jump, so they are not on this list.
_STEADY = ("total_expenses", "finance_costs", "depreciation", "bank_interest_expended", "bank_operating_expenses")
_INCOME = ("total_income", "revenue_from_operations", "bank_total_income")
_FAR = 8  # times the usual size

Group = dict[str, Fact]  # the figures of one report, scope and period, by item


def _close(a: Decimal, b: Decimal, share: str = "0.01") -> bool:
    return abs(a - b) <= max(abs(a), abs(b)) * Decimal(share)


def _groups(facts: Iterable[Fact]) -> dict[tuple, Group]:
    found: dict[tuple, Group] = {}
    for fact in facts:
        if fact.value is not None and fact.months and fact.unit == "crore":
            found.setdefault((fact.report_id, fact.scope, fact.period_end, fact.months), {})[fact.metric_key] = fact
    return found


def _income(group: Group) -> Decimal | None:
    return next((group[k].value for k in _INCOME if k in group and group[k].value > 0), None)


def find(facts: list[Fact]) -> tuple[dict[Fact, str], list[Fact]]:
    """The doubtful figures of one company with the reason, and the taxes printed with the opposite sign."""
    groups = _groups(facts)
    doubtful: dict[Fact, str] = {}
    turned: list[Fact] = []
    for group in groups.values():
        for key in (*_STEADY, "bank_provisions"):
            if key in _STEADY and key in group and group[key].value < 0:
                doubtful[group[key]] = NEGATIVE
        _check_profit(group, doubtful, turned)
        _check_bank_profit(group, doubtful)
    for scope in {f.scope for f in facts}:
        for key in _STEADY:
            mine = {place: g for place, g in groups.items()
                    if place[1] == scope and key in g and g[key] not in doubtful}
            _check_size(key, mine, doubtful)
    return doubtful, turned


def _check_size(key: str, groups: dict[tuple, Group], doubtful: dict[Fact, str]) -> None:
    """Compare a cost with its usual size, both by itself and as a share of income."""
    amounts = {place: g[key].value / place[3] for place, g in groups.items()}
    shares = {place: g[key].value / income for place, g in groups.items() if (income := _income(g))}
    annual = [place for place, g in groups.items() if g[key].report.filing_type == "annual_report"]
    basis = annual or list(groups)
    if not annual and len(basis) < 4:
        return
    usual = median(amounts[p] for p in basis)
    usual_share = median([shares[p] for p in basis if p in shares] or [Decimal(0)])

    def far(value: Decimal | None, normal: Decimal, times: Decimal = Decimal(_FAR)) -> bool:
        return value is None or normal > 0 and not normal / times <= value <= normal * times

    for place, group in groups.items():
        if place in annual:
            continue
        if far(amounts[place], usual) and far(shares.get(place), usual_share):
            doubtful[group[key]] = OUT_OF_LINE
        elif key == "total_expenses" and place in shares and far(amounts[place], usual, Decimal("1.6")) \
                and far(shares[place], usual_share, Decimal("1.6")):
            before, income = group.get("profit_before_tax"), _income(group)
            if not before or before in doubtful or not income or abs(
                    income - group[key].value - before.value) > income * Decimal("0.25"):
                doubtful[group[key]] = OUT_OF_LINE


def _check_profit(group: Group, doubtful: dict[Fact, str], turned: list[Fact]) -> None:
    before, tax, after = (group.get(k) for k in ("profit_before_tax", "tax_expense", "profit_for_year"))
    if not before or not tax or not after or before.value == 0:
        return
    if tax.value < 0 < before.value and _close(before.value + tax.value, after.value, "0.12") and not _close(
            before.value - tax.value, after.value, "0.12"):
        turned.append(tax)  # printed in brackets, because it is taken off the profit
        return
    if _close(before.value - tax.value, after.value, "0.02"):
        return
    income, costs = group.get("total_income"), group.get("total_expenses")
    by_rows = income.value - costs.value if income and costs else None
    if by_rows is not None and _close(by_rows - tax.value, after.value, "0.005") \
            or abs(before.value) < abs(after.value + tax.value) / 20:
        doubtful[before] = WRONG_BEFORE_TAX
        return
    implied, share = before.value - after.value, tax.value / before.value
    # Associates and regulated income also stand between the two profits, so only an impossible tax is held back.
    if before.value > 0 and Decimal("0.08") <= implied / before.value <= Decimal("0.45") and (
            tax.value > implied * Decimal("2.5") and share > Decimal("0.6")
            or tax.value < implied / 5 and share < Decimal("0.03")):
        doubtful[tax] = WRONG_TAX


def _check_bank_profit(group: Group, doubtful: dict[Fact, str]) -> None:
    income, provisions = group.get("bank_total_income"), group.get("bank_provisions")
    if income and provisions and provisions.value > income.value * Decimal("0.35"):
        doubtful[provisions] = OUT_OF_LINE
    before, after = group.get("bank_profit_before_tax"), group.get("bank_net_profit")
    costs = [group.get(k) for k in ("bank_interest_expended", "bank_operating_expenses", "bank_provisions")]
    if before and income and all(costs) and abs(
            income.value - sum(c.value for c in costs) - before.value) <= income.value * Decimal("0.005"):
        return  # the rows above it add up, so a profit above it only means a tax refund
    if before and after and (after.value < 0 < before.value or after.value > before.value * Decimal("1.3") > 0):
        doubtful[before] = WRONG_BEFORE_TAX


def hold_back(session: Session, company_id: int) -> set[Report]:
    """Mark the doubtful figures of a company. Returns the reports in which a figure changed."""
    session.flush()
    facts = list(session.scalars(select(Fact).join(Report).options(joinedload(Fact.report)).where(
        Fact.company_id == company_id, Report.superseded.is_(False), Report.status.in_(("ready", "needs_review")),
        Fact.review_status.in_(TRUSTED), Fact.period_end.is_not(None))))
    doubtful, turned = find(facts)
    changed = set()
    for fact, reason in doubtful.items():
        if fact.review_status == "validated":  # a figure that a person corrected stays
            fact.review_status, fact.review_note = "needs_review", reason
            changed.add(fact.report)
    for fact in turned:
        fact.value, fact.raw_value = -fact.value, -fact.raw_value
        changed.add(fact.report)
    return changed


def doubt_changed_rows(session: Session, company_id: int, facts: list[FactCandidate]) -> bool:
    """Compare a new annual report with what is already stored, before anybody relies on it.

    The results for the new year were filed weeks earlier, and the report prints the year before as well.
    If the newest year that can be compared has the other sign or is more than three times the stored
    figure, or less than a third of it, the wrong row was probably read, and the whole row waits for a
    review. Smaller differences are normal, because companies restate the year before, for example after
    a merger. Returns True when no figure is close: then it is the report of another company.
    """
    stored: dict[tuple, list[Decimal]] = {}
    for f in session.scalars(select(Fact).join(Report).where(
            Fact.company_id == company_id, Fact.unit == "crore", Fact.value.is_not(None),
            Fact.review_status.in_(TRUSTED), Report.superseded.is_(False),
            Report.status.in_(("ready", "needs_review")))):
        stored.setdefault((f.metric_key, f.scope, f.period_end, f.months), []).append(f.value)
    close: list[bool] = []
    newest: dict[tuple, bool] = {}
    for f in sorted((f for f in facts if f.period_end), key=lambda f: f.period_end):
        known = stored.get((f.metric_key, f.scope, f.period_end, f.months))
        if known and f.unit == "crore" and f.value is not None:
            close.append(any(_close(f.value, value, "0.15") for value in known))
            newest[f.metric_key, f.scope] = any(
                f.value == value or f.value * value > 0 and 1 <= 3 * f.value / value <= 9 for value in known)
    for fact in facts:
        if not newest.get((fact.metric_key, fact.scope), True):
            fact.problems.append(CHANGED)
    return len(close) >= 3 and not any(close)
