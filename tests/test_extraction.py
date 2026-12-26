from datetime import date
from decimal import Decimal as D

import pytest

from arthanetra.errors import InvalidDocument
from arthanetra.extraction.model import PageText, Word
from arthanetra.extraction.reader import read_pdf
from arthanetra.extraction.statements import extract_facts
from tests.conftest import add, make_settings
from tests.factory import BANK_INCOME, INCOME, Report, Statement, build, standard


@pytest.fixture
def extract(tmp_path):
    def run(report, profile="industrial", annual=True):
        path = tmp_path / "report.pdf"
        path.write_bytes(build(report))
        return extract_facts(read_pdf(path, make_settings(tmp_path)), profile, annual)
    return run


def pick(facts, metric, year=2025, scope="consolidated"):
    found = [f for f in facts if f.metric_key == metric and f.period_end and f.period_end.year == year
             and f.scope == scope]
    assert len(found) == 1, (metric, found)
    return found[0]


def test_revenue_and_total_income_are_different_cells(extract):
    facts = extract(standard())
    revenue, income = pick(facts, "revenue_from_operations"), pick(facts, "total_income")
    assert (revenue.value, income.value) == (D(1200), D(1300))
    assert revenue.bbox != income.bbox and revenue.row_label == "Revenue from operations"
    assert not revenue.problems


def test_consolidated_and_standalone_stay_apart(extract):
    facts = extract(standard())
    assert pick(facts, "revenue_from_operations").value == D(1200)
    assert pick(facts, "revenue_from_operations", scope="standalone").value == D(600)


def test_swapped_years_follow_the_header(extract):
    swapped = [(label, before, now) for label, now, before in INCOME]
    facts = extract(Report(statements=[Statement(
        "Consolidated Statement of Profit and Loss", swapped, columns=("March 31, 2024", "March 31, 2025"))]))
    assert pick(facts, "revenue_from_operations", 2025).value == D(1200)
    assert pick(facts, "revenue_from_operations", 2024).value == D(1000)


@pytest.mark.parametrize("unit,expected", [
    ("(Rs. in crore)", D(1200)), ("(Rs. in lakhs)", D(12)), ("(Rs. in millions)", D(120))])
def test_units_become_crore(extract, unit, expected):
    fact = pick(extract(Report(statements=[Statement(
        "Consolidated Statement of Profit and Loss", INCOME, unit)])), "revenue_from_operations")
    assert fact.value == expected and fact.raw_text == "1,200" and fact.raw_value == D(1200)


def test_missing_unit_goes_to_review(extract):
    facts = extract(Report(statements=[Statement("Consolidated Statement of Profit and Loss", INCOME, "")]))
    assert "unit" in " ".join(pick(facts, "revenue_from_operations").problems)


def test_negatives_and_dashes(extract):
    facts = extract(standard())
    assert pick(facts, "cash_flow_investing").value == D(-1050)
    rows = [*INCOME[:-1], ("Profit for the year", "(300)", "-")]
    facts = extract(Report(statements=[Statement("Consolidated Statement of Profit and Loss", rows)]))
    assert pick(facts, "profit_for_year").value == D(-300)
    assert pick(facts, "profit_for_year", 2024).value is None


def test_sums_that_do_not_add_up_go_to_review(extract):
    rows = [("Revenue from operations", "1,200", "1,000"), ("Other income", "100", "50"),
            ("Total income", "1,900", "1,050"), ("Total expenses", "900", "800")]
    facts = extract(Report(statements=[Statement("Consolidated Statement of Profit and Loss", rows)]))
    assert "Check failed" in " ".join(pick(facts, "total_income").problems)
    assert not pick(facts, "total_income", 2024).problems


def test_quarters_and_years_in_one_table(extract):
    rows = [(label, "310", "290", now, before) for label, now, before in INCOME[:1]] + [
        ("Other income", "20", "10", "100", "50"), ("Total income", "330", "300", "1,300", "1,050"),
        ("Total expenses", "225", "210", "900", "800"), ("Profit before tax", "105", "90", "400", "250")]
    statement = Statement("Audited Consolidated Statement of Financial Results", rows, columns=(
        "March 31, 2025", "December 31, 2024", "March 31, 2025", "March 31, 2024"))
    report = Report(statements=[statement])
    # Two headings over two columns each.
    from tests import factory
    original = factory._draw_statement

    def draw(c, s, company):
        span, s.span = s.span, ""
        original(c, s, company)
        edges = factory._columns(4)
        c.drawCentredString((edges[0] + edges[1]) / 2 - 25, factory.HEIGHT - 124, "Three months ended")
        c.drawCentredString((edges[2] + edges[3]) / 2 - 25, factory.HEIGHT - 124, "Year ended")
        s.span = span

    factory._draw_statement = draw
    try:
        facts = extract(report, annual=False)
    finally:
        factory._draw_statement = original
    revenue = {(f.period_end, f.months): f.value for f in facts if f.metric_key == "revenue_from_operations"}
    assert revenue == {(date(2025, 3, 31), 3): D(310), (date(2024, 12, 31), 3): D(290),
                       (date(2025, 3, 31), 12): D(1200), (date(2024, 3, 31), 12): D(1000)}


def test_bank_metrics_have_their_own_names(extract):
    report = Report("HDFC Bank Limited", [Statement("Consolidated Profit and Loss Account", BANK_INCOME)])
    keys = {f.metric_key: f.value for f in extract(report, "bank") if f.period_end.year == 2025}
    assert keys["bank_total_income"] == D(6000) and keys["bank_total_expenditure"] == D(5000)
    assert "total_income" not in keys and "revenue_from_operations" not in keys


def test_page_numbers_are_independent(extract):
    fact = pick(extract(standard()), "revenue_from_operations")
    assert (fact.page_index, fact.printed_page) == (2, "101")


def words(*rows, confidence=1.0):
    return [Word(t, x - 6 * len(t), y, x, y + 9, confidence) for y, row in rows for t, x in row]


def test_a_number_split_by_a_space_is_joined_and_reviewed():
    page = PageText(1, 600, 800, words(
        (50, [("Consolidated", 110), ("Statement", 170), ("of", 190), ("Profit", 230), ("and", 250), ("Loss", 280)]),
        (70, [("(Rs.", 450), ("crore)", 500)]), (80, [("Year", 380), ("ended", 420)]),
        (90, [("March", 380), ("2025", 410), ("March", 490), ("2024", 520)]),
        (110, [("Revenue", 90), ("from", 120), ("operations", 190), ("61,237", 410), ("59,162", 520)]),
        (130, [("Total", 80), ("income", 120), ("62,394", 410), ("60,337", 520)])))
    split = [Word("15", 484, 150, 496, 159), Word("391", 499, 150, 520, 159),
             *words((150, [("Profit", 86), ("before", 125), ("tax", 146), ("16,849", 410)]))]
    page.words += split
    fact = next(f for f in extract_facts([page], "industrial", True)
                if f.metric_key == "profit_before_tax" and f.period_end.year == 2024)
    assert fact.value == D(15391) and "split" in " ".join(fact.problems)


def test_broken_files_are_refused(app, tmp_path):
    from arthanetra.service import ImportRequest
    request = ImportRequest("INFY")
    with pytest.raises(InvalidDocument, match="not a PDF"):
        app.import_bytes(b"MZ this is a program", request)
    with pytest.raises(InvalidDocument, match="damaged"):
        app.import_bytes(b"%PDF-1.7 broken", request)
    assert app.counts()["reports"] == 0


def test_page_size_and_time_limits(tmp_path):
    from arthanetra.service import Arthanetra
    for changes, message in (({"max_pages": 2}, "limit is 2"), ({"parser_timeout_seconds": 0}, "too long"),
                             ({"max_pdf_mb": 0}, "larger than")):
        service = Arthanetra(make_settings(tmp_path / message.replace(" ", "-"), **changes))
        with pytest.raises(InvalidDocument, match=message):
            add(service, standard())
        assert service.counts()["reports"] == 0
        service.close()


def test_plural_title_and_stray_rupee_letter(extract):
    """Found with the Wipro report: "Statements of ..." and a rupee sign stored as "C"."""
    facts = extract(Report(statements=[Statement(
        "Consolidated Statements of Profit and Loss", INCOME, "(C in millions, except per share data)")]))
    revenue = pick(facts, "revenue_from_operations")
    assert (revenue.value, revenue.currency, revenue.problems) == (D(120), "INR", [])


def test_dollar_translation_column_is_ignored(extract):
    rows = [(label, before, now, "14.5") for label, now, before in INCOME]
    facts = extract(Report(statements=[Statement(
        "Consolidated Statement of Profit and Loss", rows,
        "(Rs. in crore) Convenience translation of the last column",
        ("March 31, 2024", "March 31, 2025", "March 31, 2025"))]))
    assert pick(facts, "revenue_from_operations").value == D(1200)


def test_profit_labels_with_brackets_and_minority_interests(extract):
    """Found with the Titan and Sun Pharma reports."""
    facts = extract(Report(statements=[Statement("Consolidated Statement of Profit and Loss", [
        *INCOME[:5], ("(XII) Profit for the year before non-controlling interests (IX+X+XI)", "300", "200"),
        ("(XIII) Non-controlling interests", "20", "10"),
        ("(XIV) Profit for the year attributable to owners of the parent company (XII-XIII)", "280", "190")])]))
    assert pick(facts, "profit_for_year").value == D(300)
    assert pick(facts, "profit_attributable_owners").value == D(280)


def test_liabilities_held_for_sale_do_not_fail_the_check(extract):
    rows = [("Total equity", "1,200", "1,000"), ("Total non-current liabilities", "300", "300"),
            ("Total current liabilities", "490", "490"), ("Total liabilities", "800", "800"),
            ("Total equity and liabilities", "2,000", "1,800")]
    facts = extract(Report(statements=[Statement("Consolidated Balance Sheet", rows, span="As at")]))
    assert not any(f.problems for f in facts)
