"""One small page for each report layout that the statement reader once got wrong.

The layouts come from the 2025-26 annual reports of the companies named in the tests.
The figures are invented.
"""

import time
from decimal import Decimal as D

import pytest
from reportlab.pdfgen.canvas import Canvas

from arthanetra.extraction.model import PageText, Word
from arthanetra.extraction.reader import _run_worker, pages_from
from arthanetra.extraction.statements import extract_facts
from arthanetra.numbers import detect_currency, detect_unit
from arthanetra.retrieval.chunk import chunk_pages

HEAD = ["(Rs. in crore)", "Particulars | March 31, 2026 | March 31, 2025"]
PROFIT = ["Consolidated Statement of Profit and Loss", *HEAD]
BALANCE = ["Consolidated Balance Sheet", *HEAD]


def draw(rows, edges=(420, 520), left=40.0, top=30.0, step=14.0):
    """Words of a page. "Label | 10 | 9" puts 10 and 9 at the right edges of the columns."""
    found = []
    for number, row in enumerate(rows):
        label, *cells = (part.strip() for part in row.split("|"))
        y, x = top + step * number, left
        for word in label.split():
            found.append(Word(word, x, y, x + 5 * len(word), y + 9))
            x += 5 * len(word) + 3
        for edge, cell in zip(edges, cells, strict=False):
            x = edge
            for word in reversed(cell.split()):
                found.append(Word(word, x - 5 * len(word), y, x, y + 9))
                x -= 5 * len(word) + 3
    return found


def read(*pages, profile="industrial"):
    made = [PageText(i, 600, 800, draw(p) if isinstance(p[0], str) else p) for i, p in enumerate(pages, 1)]
    facts = extract_facts(made, profile, True)
    return {f.metric_key: f for f in facts if f.period_end and f.period_end.year == 2026}


def test_equity_total_without_a_label_is_recognised_by_its_sum():  # Tata Motors, UltraTech
    rows = [*BALANCE, "Total assets | 900 | 800", "EQUITY", "Equity share capital | 100 | 100",
            "Other equity | 400 | 300", "Non-controlling interests | 50 | 40", "| 550 | 440",
            "Total equity and liabilities | 900 | 800"]
    equity = read(rows)["total_equity"]
    assert equity.value == D(550) and "without a label" in equity.row_label
    rows[-2] = "| 560 | 440"  # it no longer adds up, so nobody can say what this number is
    assert "total_equity" not in read(rows)


def test_equity_before_minority_interest_is_not_the_total():
    rows = [*BALANCE, "Total assets | 900 | 800", "EQUITY", "Equity share capital | 100 | 100",
            "Other equity | 400 | 300", "| 500 | 400", "Non-controlling interests | 50 | 40", "| 550 | 440",
            "Total equity and liabilities | 900 | 800"]
    assert read(rows)["total_equity"].value == D(550)


def test_revenue_total_without_a_label():  # Hindustan Petroleum
    facts = read([*PROFIT, "Revenue from operations", "Sale of products | 900 | 800",
                  "Other operating revenue | 100 | 50", "| 1,000 | 850", "Other income | 20 | 10",
                  "Total income | 1,020 | 860", "Profit for the year | 90 | 80"])
    assert facts["revenue_from_operations"].value == D(1000) and not facts["total_income"].problems


def test_parts_and_totals_in_two_columns_under_one_date():  # BHEL, Trent
    words = draw(["Consolidated Balance Sheet", "(Rs. in crore)"]) + draw(
        ["Particulars | March 31, 2026 | March 31, 2025"], (400, 530), top=58) + draw(
        ["Inventories | 70 | | 60", "Trade receivables | 30 | | 20", "Total assets | | 900 | | 800",
         "Total equity | | 500 | | 400", "Total non-current liabilities | | 100 | | 100",
         "Total current liabilities | | 300 | | 300", "Total equity and liabilities | | 900 | | 800",
         "Cash | 11 | | 12", "Loans | 13 | | 14"], (370, 430, 500, 560), top=80)
    facts = read(words)
    assert facts["total_assets"].value == D(900) and facts["total_equity"].value == D(500)


def test_three_columns_under_each_date():  # ITC prints parts, subtotals and totals
    words = draw(["Consolidated Balance Sheet", "(Rs. in crore)"]) + draw(
        ["Particulars | March 31, 2026 | March 31, 2025"], (400, 540), top=58) + draw(
        ["Investments | 194 | | | 206", "Loans | 3 | 197 | | 6 | 212", "Inventories | | 179 | | | 150",
         "Goodwill | | 60 | 889 | | 57 | 840", "Total assets | | | 889 | | | 840", "Current liabilities",
         "Borrowings | 20 | | | 1", "Trade payables | 9 | 29 | | 8 | 9", "Provisions | | 4 | 33 | | 5 | 14",
         "Total equity and liabilities | | | 889 | | | 840"], (305, 350, 396, 445, 490, 536), top=80)
    facts = extract_facts([PageText(1, 600, 800, words)], "industrial", True)
    assert {(f.metric_key, f.period_end.year): f.value for f in facts} == {
        ("total_assets", 2026): D(889), ("total_assets", 2025): D(840),
        ("borrowings_current", 2026): D(20), ("borrowings_current", 2025): D(1),
        ("total_equity_and_liabilities", 2026): D(889), ("total_equity_and_liabilities", 2025): D(840)}


def test_borrowings_under_a_numbered_heading():  # Titan
    facts = read([*BALANCE, "Total assets | 900 | 800", "(1) Non-current liabilities", "(i) Borrowings | 93 | 595",
                  "(2) Current liabilities", "(i) Borrowings | 285 | 691"])
    assert facts["borrowings_non_current"].value == D(93) and facts["borrowings_current"].value == D(285)


def test_two_statements_side_by_side_on_one_page():  # Bharti Airtel
    left = draw([*BALANCE, "Total assets | 900 | 800", "Total equity | 500 | 400", "Total liabilities | 400 | 400",
                 "Total equity and liabilities | 900 | 800", *(f"Note {c} about assets | 1{i} | 1{i}"
                                                               for i, c in enumerate("abcdefgh"))])
    right = [Word(w.text, w.x0 + 600, w.top, w.x1 + 600, w.bottom) for w in draw(
        [*PROFIT, "Revenue from operations | 700 | 600", "Other income | 20 | 10", "Total income | 720 | 610",
         "Total expenses | 600 | 500", "Profit for the year | 90 | 80",
         *(f"Item {c} of costs | 2{i} | 2{i}" for i, c in enumerate("abcdefgh"))])]
    facts = extract_facts([PageText(1, 1200, 800, left + right)], "industrial", True)
    found = {f.metric_key: f.value for f in facts if f.period_end.year == 2026}
    assert found["total_assets"] == D(900) and found["revenue_from_operations"] == D(700)


@pytest.mark.parametrize("rows,expected", [
    (["Earnings per equity share", "Continuing operations:", "Basic | 5.00 | 4.00", "Discontinued operations:",
      "Basic | 1.00 | 1.00", "Total operations:", "Basic | 6.00 | 5.00"], D("6.00")),  # Shriram Finance
    (["Earnings per equity share", "Basic", "Continuing operations | 5.00 | 4.00",
      "Discontinued operations | 1.00 | 1.00", "Continuing and discontinued operations | 6.00 | 5.00"],
     D("6.00")),  # Adani Enterprises
    (["Earnings per share for continuing operations", "Basic | 5.00 | 4.00", "Diluted | 4.90 | 3.90"], D("5.00")),
])
def test_earnings_per_share_covers_all_operations(rows, expected):
    facts = read([*PROFIT, "Revenue from operations | 700 | 600", "Profit for the year | 90 | 80", *rows])
    assert facts["eps_basic"].value == expected


def test_settlement_fund_between_equity_and_liabilities():  # BSE
    rows = [*BALANCE, "Total assets | 1,000 | 900", "Total equity | 500 | 450",
            "Core settlement guarantee fund | 125 | 113", "Total non-current liabilities | 75 | 57",
            "Total current liabilities | 300 | 280", "Total equity and liabilities | 1,000 | 900"]
    assert not read(rows)["total_equity"].problems
    rows[5:6] = ["Deferred revenue | 100 | 100", "Regulatory deferral account | 25 | 13"]  # NTPC has two such rows
    assert not read(rows)["total_equity"].problems
    rows[4] = "Total equity | 510 | 450"
    assert "Check failed" in read(rows)["total_equity"].problems[0]


def test_joint_venture_statements_do_not_replace_the_group():  # Eicher Motors
    def company(factor):
        return [[*PROFIT, f"Revenue from operations | {7 * factor}00 | 600", f"Profit for the year | {factor}90 | 80"],
                [*BALANCE, f"Total assets | {9 * factor}00 | 800", f"Total equity | {5 * factor}00 | 400"],
                ["Consolidated Statement of Cash Flows", *HEAD,
                 f"Net cash generated from operating activities | {factor}50 | 40",
                 "Net cash used in investing activities | (10) | (9)"]]
    pages = [*company(1), *([["Notes to the accounts"]] * 20), *company(3)]
    facts = read(*pages)
    assert facts["revenue_from_operations"].value == D(700) and facts["cash_flow_operating"].value == D(150)


def test_summary_in_the_directors_report_is_not_a_statement():  # Larsen & Toubro
    assert not read(["Financial Results:", *HEAD, "Revenue from operations | 700 | 600",
                     "Profit for the year | 90 | 80"])


def test_bank_rows_with_spaces_between_digit_groups():  # Union Bank writes 1,23,45,678 as "123 45 678"
    rows = ["Consolidated Profit and Loss Account", "(Rs. in thousand)",
            "Particulars | March 31, 2026 | March 31, 2025", "I. INCOME",
            "Interest earned | 126371 19 93 | 117005 11 10",
            "Other income | 20000 00 00 | 18000 00 00", "Total | 146371 19 93 | 135005 11 10", "II. EXPENDITURE",
            "Interest expended | 80000 00 00 | 70000 00 00", "Operating expenses | 30000 00 00 | 30000 00 00"]
    assert read(rows, profile="bank")["bank_interest_earned"].raw_value == D("1263711993")


def test_total_expenditure_is_not_the_total_of_the_appropriations():  # Axis Bank
    rows = ["Consolidated Profit and Loss Account", *HEAD, "I. INCOME", "Interest earned | 500 | 400",
            "Other income | 100 | 90", "Total Income | 600 | 490", "II. EXPENDITURE", "Interest expended | 300 | 250",
            "Operating expenses | 100 | 90", "Provisions and contingencies | 50 | 40", "Total Expenditure | 450 | 380",
            "Net profit for the year | 150 | 110", "Appropriations/Transfers:", "Balance carried over | 170 | 120",
            "Total | 170 | 120"]
    facts = read(rows, profile="bank")
    assert facts["bank_total_expenditure"].value == D(450) and not any(f.problems for f in facts.values())


def test_hindi_text_before_an_english_label():  # Bank of Baroda and other public banks
    rows = ["Consolidated Profit and Loss Account", *HEAD, "I. INCOME", "अर्जित ब्याज Interest earned | 500 | 400",
            "अन्य आय Other income | 100 | 90", "कुल Total | 600 | 490"]
    facts = read(rows, profile="bank")
    assert facts["bank_interest_earned"].value == D(500) and facts["bank_other_income"].value == D(100)


@pytest.mark.parametrize("text,unit", [
    ("(All amounts are in millions of Indian Rupee)", "million"), ("(R in ‘000s)", "thousand"),
    ("(All amounts in J million, unless otherwise stated)", "million")])  # Airtel, RBL Bank, Nestle
def test_ways_to_write_the_currency(text, unit):
    assert (detect_unit(text), detect_currency(text, unit)) == (unit, "INR")


def test_decoration_does_not_make_a_report_look_scanned():  # NHPC draws 13,000 shapes on every page
    def raw(index, curves):
        words = [[w.text, w.x0, w.top, w.x1, w.bottom] for w in draw(["Revenue from operations grew this year"] * 9)]
        return {"index": index, "width": 600, "height": 800, "words": words, "image_share": 0.0, "curves": curves,
                "characters": 300}
    pages = pages_from([raw(i, 13_000) for i in range(1, 30)] + [raw(30, 25_000)])
    assert {p.method for p in pages[:29]} == {"direct_text"} and pages[29].method == "embedded_ocr"


def test_labels_of_a_chart_are_not_mixed_into_the_text_beside_it():  # HDFC Bank
    text = draw(["Our deposits grew by eleven percent during the year",
                 "because more families opened savings accounts",
                 "and existing customers kept larger balances with us",
                 "in every region where the bank has branches",
                 "while the cost of funds stayed close to last year",
                 "and the share of retail deposits rose once more"])
    chart = draw(["2025-26 27,14,715", "2024-25 24,52,687", "2023-24 23,79,786", "2022-23 18,83,395"], left=400,
                 top=36, step=19)
    whole = " ".join(chunk_pages([PageText(1, 600, 800, text + chart)])[0].text.split())
    assert "during the year because more families opened savings accounts and existing" in whole


def test_a_repeated_pattern_is_counted_without_losing_the_text(tmp_path):
    canvas = Canvas(str(tmp_path / "pattern.pdf"), pageCompression=1)
    canvas.beginForm("pattern")
    for i in range(1500):
        canvas.circle(i % 500, i // 5, 3)  # four curves, one shape
    canvas.drawString(50, 700, "Total 10 20 m 1 2 3 4 5 6 c")  # looks like pen moves, but is text
    canvas.endForm()
    for number in (1, 2):
        canvas.doForm("pattern")
        canvas.drawString(50, 500, f"Page {number}")
        canvas.showPage()
    canvas.save()
    # The worker changes pdfminer for its whole process, so it runs in its own.
    pages = _run_worker(tmp_path / "pattern.pdf", ["1", "2"], time.monotonic() + 60)
    assert [p["curves"] for p in pages] == [1500, 1500]
    assert [" ".join(w[0] for w in p["words"]) for p in pages] == [
        f"Total 10 20 m 1 2 3 4 5 6 c Page {n}" for n in (1, 2)]


def test_bad_loan_ratios_belong_to_the_balance_sheet_before_them():  # Punjab National Bank and others
    sheet = ["Standalone Balance Sheet", *HEAD, "CAPITAL AND LIABILITIES", "Deposits | 900 | 800",
             "Total | 1,000 | 900", "ASSETS", "Advances | 700 | 600", "Total | 1,000 | 900"]
    facts = read(sheet, ["Notes to the accounts", "Particulars | March 31, 2026 | March 31, 2025",
                         "Gross NPA to gross advances | 2.95% | 3.95%"], profile="bank")
    ratio = facts["bank_gross_npa_pct"]
    assert (ratio.scope, ratio.scope_basis, ratio.problems) == ("standalone", "inferred", [])


def test_a_summary_with_no_scope_does_not_ask_for_a_review():  # NBCC, Vishal Mega Mart
    summary = ["Statement of Profit and Loss", *HEAD, "Revenue from operations | 701 | 600", "Other income | 9 | 8",
               "Total income | 710 | 608", "Profit for the year | 91 | 80"]
    rows = ["Revenue from operations | 700 | 600", "Other income | 10 | 8", "Total income | 710 | 608",
            "Profit for the year | 90 | 80"]
    pages = [["Consolidated Statement of Profit and Loss", *HEAD, *rows], ["x"], ["x"], ["x"], ["x"], ["x"], ["x"],
             ["x"], ["Standalone Statement of Profit and Loss", *HEAD, *rows]]
    facts = extract_facts([PageText(i, 600, 800, draw(p)) for i, p in enumerate([*pages[:4], summary, *pages[4:]], 1)],
                          "industrial", True)
    assert {f.scope for f in facts} == {"consolidated", "standalone"} and not any(f.problems for f in facts)
