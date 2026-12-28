"""Figures that do not fit the other periods of the same company are held back."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from arthanetra import plausible
from arthanetra.db import Fact, Report
from arthanetra.extraction.results import Row, name_row
from tests.conftest import add
from tests.factory import QUARTER, quarterly, results_filing, standard

QUARTERS = [date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31), date(2025, 3, 31), date(2025, 6, 30)]
USUAL = {"total_income": 1000, "total_expenses": 800, "depreciation": 40, "finance_costs": 20,
         "profit_before_tax": 200, "tax_expense": 50, "profit_for_year": 150}
BANK = {"bank_total_income": 1000, "bank_interest_expended": 500, "bank_operating_expenses": 200,
        "bank_provisions": 50, "bank_profit_before_tax": 250, "bank_net_profit": 190}


def company(rows: dict, last: dict) -> list[Fact]:
    """Five quarters with the same figures, except for those in `last`."""
    facts = []
    for number, end in enumerate(QUARTERS):
        report = Report(id=number, filing_type="quarterly_results", period_end=end)
        values = rows | (last if end == QUARTERS[-1] else {})
        facts += [Fact(report=report, report_id=number, metric_key=key, scope="consolidated", period_end=end,
                       months=3, unit="crore", value=D(str(value)), raw_value=D(str(value)))
                  for key, value in values.items()]
    return facts


@pytest.mark.parametrize("rows,last,held,reason", [
    (USUAL, {"depreciation": 4000}, "depreciation", plausible.OUT_OF_LINE),  # a lost decimal point
    (USUAL, {"finance_costs": -20}, "finance_costs", plausible.NEGATIVE),
    (USUAL, {"total_expenses": 80}, "total_expenses", plausible.OUT_OF_LINE),
    (USUAL, {"profit_before_tax": 2}, "profit_before_tax", plausible.WRONG_BEFORE_TAX),
    (USUAL, {"tax_expense": 2}, "tax_expense", plausible.WRONG_TAX),
    (BANK, {"bank_provisions": 700}, "bank_provisions", plausible.OUT_OF_LINE),
    (BANK, {"bank_interest_expended": 5}, "bank_interest_expended", plausible.OUT_OF_LINE),
    (BANK, {"bank_profit_before_tax": 25}, "bank_profit_before_tax", plausible.WRONG_BEFORE_TAX)])
def test_a_figure_that_cannot_be_right_is_found(rows, last, held, reason):
    doubtful, turned = plausible.find(company(rows, last))
    assert {(f.metric_key, f.period_end): why for f, why in doubtful.items()} == {(held, QUARTERS[-1]): reason}
    assert not turned


@pytest.mark.parametrize("rows,last", [
    (USUAL, {}), (BANK, {}),
    (USUAL, {k: v * 3 for k, v in USUAL.items()}),  # the whole company grew
    (USUAL, {"total_expenses": 1100, "profit_before_tax": -100, "tax_expense": 0, "profit_for_year": -100}),
    (USUAL, {"tax_expense": -30, "profit_for_year": 230}),  # a tax refund
    (BANK, {"bank_net_profit": 350})])  # a refund again: the rows above the profit still add up
def test_unusual_but_possible_figures_stay(rows, last):
    assert plausible.find(company(rows, last)) == ({}, [])


def test_a_tax_in_brackets_is_turned():
    doubtful, turned = plausible.find(company(USUAL, {"tax_expense": -50}))
    assert not doubtful and [(f.metric_key, f.value) for f in turned] == [("tax_expense", D(-50))]


def test_an_import_holds_back_what_does_not_fit(app):
    add(app, standard())
    rows = [(name, "2,000", *values[1:]) if name.startswith("Depreciation") else (name, *values)
            for name, *values in QUARTER]
    add(app, results_filing(quarterly(rows)), filing_type="quarterly_results")
    end = date(2025, 9, 30)
    with app.database.session() as session:
        fact = session.scalar(select(Fact).where(Fact.metric_key == "depreciation", Fact.period_end == end,
                                                 Fact.months == 3))
        assert fact.review_status == "needs_review" and fact.review_note
        fact.review_status = "corrected"
    with app.database.session() as session:
        assert not plausible.hold_back(session, app.company("INFY").id)  # a person's correction stays


@pytest.mark.parametrize("above,found", [("", True), ("Total expenditure excluding", False)])
def test_costs_without_provisions_are_not_the_provisions(above, found):
    row = Row(None, "provisions and contingencies", [], before=above)
    assert bool(name_row(row, ("bank_provisions",))) is found
