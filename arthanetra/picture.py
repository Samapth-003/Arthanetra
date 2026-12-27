"""What the company page and the list of companies show: one period against an earlier one."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .changes import Change, Figure, Table, add_worked_out, change, like_for_like, quarters, years
from .db import Company, Fact
from .extraction.results import shift

QUARTER, YEAR = 3, 12  # months

_COMPANY = ["revenue_from_operations", "other_income", "total_expenses", "finance_costs", "depreciation",
            "profit_before_tax", "tax_expense", "profit_for_year", "net_margin", "eps_basic", "cash_flow_operating",
            "total_assets", "total_equity"]
_BANK = ["bank_total_income", "bank_interest_earned", "bank_interest_expended", "bank_nii_calculated",
         "bank_other_income", "bank_operating_expenses", "bank_provisions", "bank_profit_before_tax",
         "bank_net_profit", "eps_basic", "bank_gross_npa_pct", "bank_net_npa_pct", "bank_deposits", "bank_advances"]
_INSURER = ["insurer_gross_premium", "total_income", "profit_before_tax", "tax_expense", "profit_for_year",
            "eps_basic", "insurer_total_funds"]
ROWS = {"industrial": _COMPANY, "nbfc": _COMPANY, "bank": _BANK, "insurer": _INSURER}
# The four figures on the cards, then the two that also have a chart over time.
CARDS = {"industrial": ["revenue_from_operations", "profit_for_year", "net_margin", "eps_basic"],
         "nbfc": ["revenue_from_operations", "profit_for_year", "net_margin", "eps_basic"],
         "bank": ["bank_nii_calculated", "bank_net_profit", "bank_gross_npa_pct", "eps_basic"],
         "insurer": ["insurer_gross_premium", "profit_for_year", "total_income", "eps_basic"]}
SALES = {"industrial": "revenue_from_operations", "nbfc": "revenue_from_operations", "bank": "bank_total_income",
         "insurer": "insurer_gross_premium"}
PROFIT = {"industrial": "profit_for_year", "nbfc": "profit_for_year", "bank": "bank_net_profit",
          "insurer": "profit_for_year"}

NAMES = {
    "revenue_from_operations": "Revenue", "total_expenses": "Total costs", "finance_costs": "Interest cost",
    "profit_for_year": "Net profit", "net_margin": "Net margin", "eps_basic": "Earnings per share",
    "tax_expense": "Tax", "cash_flow_operating": "Cash from operations", "total_equity": "Shareholders' funds",
    "bank_total_income": "Total income", "bank_interest_earned": "Interest earned",
    "bank_interest_expended": "Interest paid", "bank_nii_calculated": "Net interest income",
    "bank_other_income": "Other income", "bank_operating_expenses": "Operating costs",
    "bank_provisions": "Provisions for bad loans", "bank_profit_before_tax": "Profit before tax",
    "bank_net_profit": "Net profit", "bank_gross_npa_pct": "Bad loans, gross", "bank_net_npa_pct": "Bad loans, net",
    "insurer_gross_premium": "Premium received", "insurer_total_funds": "Total funds",
}
# More of these is not better, so the page says so beside the colours.
COSTS = {"total_expenses", "finance_costs", "depreciation", "tax_expense", "bank_interest_expended",
         "bank_operating_expenses", "bank_provisions", "bank_gross_npa_pct", "bank_net_npa_pct"}


def name_of(key: str) -> str:
    from .metrics import metric_label

    return NAMES.get(key) or metric_label(key)


@dataclass
class Item:
    key: str
    name: str
    before: Figure | None
    now: Figure | None
    change: Change | None

    @property
    def unit(self) -> str:
        return (self.now or self.before).unit


@dataclass
class Picture:
    company: Company
    scope: str
    months: int
    now: date
    before: date
    items: list[Item] = field(default_factory=list)
    table: Table = field(default_factory=dict)

    def item(self, key: str) -> Item | None:
        return next((i for i in self.items if i.key == key), None)

    @property
    def reports(self) -> list:
        """The reports behind the figures, most used first."""
        used: dict[int, list] = {}
        for item in self.items:
            for fact in item.now.facts if item.now else []:
                used.setdefault(fact.report_id, []).append(fact)
        return [facts[0].report for facts in sorted(used.values(), key=len, reverse=True)]


class History:
    """All the trusted figures of one company, sorted into quarters and years."""

    def __init__(self, company: Company, facts: list[Fact]):
        self.company = company
        self.by_scope: dict[str, list[Fact]] = {}
        for fact in facts:
            if fact.scope in ("consolidated", "standalone"):
                self.by_scope.setdefault(fact.scope, []).append(fact)
        self._tables: dict[tuple[str, int], Table] = {}

    def table(self, scope: str, months: int) -> Table:
        if (scope, months) not in self._tables:
            table = (quarters if months == QUARTER else years)(self.by_scope.get(scope, []))
            add_worked_out(table)
            self._tables[scope, months] = table
        return self._tables[scope, months]

    def periods(self, scope: str, months: int) -> list[date]:
        """Periods with sales or profit, newest first."""
        table = self.table(scope, months)
        ends = {*table.get(SALES[self.company.profile], {}), *table.get(PROFIT[self.company.profile], {})}
        return sorted(ends, reverse=True)

    def scopes(self, months: int) -> list[str]:
        """The whole group first, if its newest period is as recent as that of the company alone."""
        found = {s: self.periods(s, months) for s in ("consolidated", "standalone")}
        return sorted((s for s in found if found[s]), key=lambda s: (-found[s][0].toordinal(), s))

    def earlier(self, scope: str, months: int, now: date) -> list[date]:
        """The periods to compare with that have figures: a year before, then the one just before."""
        known = set(self.periods(scope, months))
        choices = [shift(now, -12)] if months == YEAR else [shift(now, -12), shift(now, -3)]
        return [d for d in choices if d in known]

    def picture(self, scope: str, months: int, now: date, before: date) -> Picture:
        table, facts = self.table(scope, months), self.by_scope.get(scope, [])
        items = []
        for key in ROWS[self.company.profile]:
            present, earlier = like_for_like(facts, table, key, now, before, months)
            name = name_of(key)
            if key in ("net_margin", "bank_nii_calculated"):
                present, earlier = self._worked_out(key, facts, table, now, before, months)
            elif present is None and key.startswith("bank_") and key.endswith("npa_pct"):
                # Banks print this share for the bank alone, also when they report as a group.
                present, earlier = like_for_like(self.by_scope.get("standalone", []),
                                                 self.table("standalone", months), key, now, before, months)
                name += " (bank alone)"
            if present is None:
                continue
            moved = change(earlier.value, present.value, present.unit) if earlier else None
            items.append(Item(key, name, earlier, present, moved))
        return Picture(self.company, scope, months, now, before, items, table)

    @staticmethod
    def _worked_out(key: str, facts, table: Table, now: date, before: date, months: int):
        """Use the same two figures that the rest of the page shows."""
        parts = (("revenue_from_operations", "profit_for_year") if key == "net_margin"
                 else ("bank_interest_earned", "bank_interest_expended"))
        pairs = {k: like_for_like(facts, table, k, now, before, months) for k in parts}
        result = []
        for i, end in enumerate((now, before)):
            small: Table = {k: {end: pair[i]} for k, pair in pairs.items() if pair[i]}
            add_worked_out(small)
            result.append(small.get(key, {}).get(end))
        return result[0], result[1]


@dataclass
class Summary:
    """One line in the list of companies."""

    company: Company
    now: date | None = None
    before: date | None = None
    scope: str = ""
    sales: Item | None = None
    profit: Item | None = None


def summary(history: History, months: int, against_year_ago: bool = True) -> Summary:
    company = history.company
    scopes = history.scopes(months)
    if not scopes:
        return Summary(company)
    scope = scopes[0]
    now = history.periods(scope, months)[0]
    before = shift(now, -12 if against_year_ago or months == YEAR else -3)
    view = history.picture(scope, months, now, before)
    return Summary(company, now, before, scope, view.item(SALES[company.profile]), view.item(PROFIT[company.profile]))
