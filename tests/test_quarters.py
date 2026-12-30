"""Quarterly results: the reader, the changes, what the pages show, and the automatic fetching."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from arthanetra import cli, feeds, starter
from arthanetra.changes import DOWN, FLAT, UP, change, quarters, short_label, tiny_label, years
from arthanetra.db import Database, Report
from arthanetra.errors import BlockedSource, InvalidDocument, NotAvailable
from arthanetra.extraction.ocr import tilt_of, words_from_boxes
from arthanetra.extraction.reader import read_pdf
from arthanetra.extraction.results import (
    NOT_ADDING,
    NOT_ANNUAL,
    NOT_TOTAL,
    loose_number,
    read_results,
    stated_quarter,
)
from arthanetra.fetch import download_report
from arthanetra.picture import QUARTER, YEAR
from arthanetra.qa import Filters
from arthanetra.service import Arthanetra
from arthanetra.updates import Updater
from tests.conftest import add, make_settings
from tests.factory import QUARTER as ROWS
from tests.factory import build, quarterly, results_filing, standard

NOW, BEFORE, LAST_YEAR = date(2025, 9, 30), date(2025, 6, 30), date(2024, 9, 30)
SOURCE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/test.pdf"


def read(tmp_path, *statements, profile="industrial", known=None):
    path = tmp_path / "filing.pdf"
    path.write_bytes(build(results_filing(*statements)))
    pages = read_pdf(path, make_settings(tmp_path))
    quarter = stated_quarter(pages)
    assert quarter == NOW
    return {(f.metric_key, f.scope, f.period_end, f.months): f for f in read_results(pages, profile, quarter,
                                                                                      known or {})}


def changed(label, place, value):
    """The usual rows with one misread number."""
    return [(name, *(value if i == place and name == label else v for i, v in enumerate(values)))
            for name, *values in ROWS]


# ---------------------------------------------------------------- reading the table


def test_every_column_gets_its_period(tmp_path):
    found = read(tmp_path)
    row = {(end, months): f.raw_value for (key, _, end, months), f in found.items()
           if key == "revenue_from_operations"}
    assert row == {(NOW, 3): 330, (BEFORE, 3): 300, (LAST_YEAR, 3): 310, (NOW, 6): 630, (LAST_YEAR, 6): 600,
                   (date(2025, 3, 31), 12): 1200}
    assert found["eps_basic", "consolidated", NOW, 3].raw_value == D("9.00")
    assert not [f for f in found.values() if f.problems]


@pytest.mark.parametrize("label,place,value,problem", [
    ("Revenue from operations", 0, "380", NOT_ADDING), ("Total income", 1, "825", NOT_TOTAL),
    ("Revenue from operations", 5, "1,920", NOT_ANNUAL)])
def test_a_misread_number_is_held_back(tmp_path, label, place, value, problem):
    known = {"consolidated": {"revenue_from_operations": D(1200)}}
    found = read(tmp_path, quarterly(changed(label, place, value)), known=known)
    assert any(problem in f.problems for f in found.values())
    wrong = [f for f in found.values() if f.raw_value == D(value.replace(",", ""))]
    assert wrong and all(f.problems for f in wrong)


def test_only_the_number_that_lost_its_point_is_held_back(tmp_path):
    printed = {"Other income": "2055", "Total income": "330.55"}  # the page says 20.55
    rows = [(name, *(printed.get(name, v) if i == 2 else v for i, v in enumerate(values))) for name, *values in ROWS]
    found = read(tmp_path, quarterly(rows))
    held = {key for (key, _, end, months), f in found.items() if (end, months) == (LAST_YEAR, 3) and f.problems}
    assert held == {"other_income"}


LAST_LINES = [("Profit before tax", "120", "100", "100", "220", "195", "400"),
              ("Total tax expense", "30", "25", "25", "55", "50", "100")]


@pytest.mark.parametrize("rows,annual", [
    ([("Profit after tax", "90", "75", "75", "165", "145", "300"),  # the line above the minority shareholders
      ("Less: Minority interest", "9", "7", "8", "16", "15", "30"),
      ("Profit for the period", "81", "68", "67", "149", "130", "270")], None),
    ([("Less: Share of profit of minority shareholders", "9", "7", "8", "16", "15", "30"),  # no such line
      ("Profit for the period", "81", "68", "67", "149", "130", "270")], None),
    ([("Net profit after taxes", "88", "74", "74", "162", "143", "295"),  # associates come after it
      ("Share in profit of associates", "2", "1", "1", "3", "2", "5"),
      ("Minority interest", "9", "7", "8", "16", "15", "30"),
      ("Profit for the period", "81", "68", "67", "149", "130", "270")], 300)])
def test_the_profit_of_a_group_includes_the_minority_shareholders(tmp_path, rows, annual):
    """As in annual reports. Where a filing has several lines, the annual report says which one it is."""
    known = {"consolidated": {"profit_for_year": D(annual)}} if annual else {}
    found = read(tmp_path, quarterly([*ROWS[:3], *LAST_LINES, *rows]), known=known)
    assert found["profit_for_year", "consolidated", NOW, 3].value == 90


def test_a_number_that_was_cut_off_is_not_used():
    assert loose_number("4,68,") == (None, 0) and loose_number("4,68,811.53") == (D("468811.53"), 2)


def test_the_full_table_wins_over_a_short_one(tmp_path):
    """A summary for newspapers can be misread in a way that its few rows do not show."""
    short = [("Total income", "685", "645", "360", "325", "330", "1,300"),
             ("Profit before tax", "220", "195", "120", "100", "100", "400"),
             ("Profit for the period", "165", "145", "90", "75", "75", "300")]
    found = read(tmp_path, quarterly(short, "Extract of Consolidated Financial Results"), quarterly())
    assert found["profit_for_year", "consolidated", NOW, 3].raw_value == 90
    assert found["total_income", "consolidated", NOW, 3].raw_value == 360


def test_group_and_parent_tables_stay_apart(tmp_path):
    half = [(name, *(f"{float(v.replace(',', '')) / 2:,.2f}" for v in values)) for name, *values in ROWS]
    found = read(tmp_path, quarterly(half, "Statement of Standalone Financial Results"), quarterly())
    assert found["profit_for_year", "standalone", NOW, 3].raw_value == 45
    assert found["profit_for_year", "consolidated", NOW, 3].raw_value == 90


def test_the_premium_of_an_insurer_is_added_up(tmp_path):
    rows = [("First year premium", "50", "40", "45", "90", "85", "190"),
            ("Renewal premium", "100", "80", "90", "180", "165", "370"),
            ("Single premium", "50", "40", "45", "90", "80", "190"),
            ("Net premium income", "195", "156", "176", "351", "322", "731"),
            ("Profit before tax", "20", "18", "19", "38", "36", "75"),
            ("Profit after tax", "18", "16", "17", "34", "32", "68"),
            ("Basic EPS (Rs.)", "1.80", "1.60", "1.70", "3.40", "3.20", "6.80")]
    found = read(tmp_path, quarterly(rows, "Statement of Standalone Audited Results"), profile="insurer")
    assert found["insurer_gross_premium", "standalone", NOW, 3].raw_value == 200


def test_a_leaning_scan_is_straightened():
    """Each figure must stay beside its own label, also when the page leans by one row."""
    straight = [(f"{'label' if x < 100 else 'figure'}{row}", 0.99, (x, 40 + 12 * row, x + 40, 50 + 12 * row))
                for row in range(20) for x in (20, 300, 560)]
    lean = 0.022
    leaning = [(t, s, (x0, y0 + lean * x0, x1, y1 + lean * x0)) for t, s, (x0, y0, x1, y1) in straight]
    assert tilt_of(straight) == 0 and tilt_of(leaning) == pytest.approx(lean, abs=0.003)
    middle = {}
    for word in words_from_boxes(leaning, 1.0):
        middle.setdefault(word.text.lstrip("abefgilru"), []).append((word.top + word.bottom) / 2)
    assert all(max(m) - min(m) < 4 for m in middle.values())


# ---------------------------------------------------------------- up, down or little changed


@pytest.mark.parametrize("before,now,direction,text", [
    (100, 108, UP, "+8.0%"), (100, 90, DOWN, "-10.0%"), (100, 102, FLAT, "+2.0%"),
    (100, D("102.04"), FLAT, "+2.0%"), (100, D("98.5"), FLAT, "-1.5%"),
    (100, D("102.1"), UP, "+2.1%"), (100, 100, FLAT, "0.0%"), (100, -5, DOWN, "Now a loss"),
    (-20, 5, UP, "Now a profit"), (-20, -10, UP, "Smaller loss"), (-20, -30, DOWN, "Bigger loss"),
    (-200, -201, FLAT, "Loss about the same"), (0, 4, UP, "From zero")])
def test_the_change_and_its_direction(before, now, direction, text):
    found = change(D(before), D(now))
    assert (found.direction, found.text) == (direction, text)


def test_shares_change_in_points_and_gaps_have_no_change():
    assert change(D("4.20"), D("3.90"), "percent").text == "-0.30 points"
    assert change(None, D(1)) is None and change(D(0), D(0)) is None


def test_names_of_periods():
    assert short_label(NOW, 3) == "Q2 FY26 (Jul–Sep 2025)" and tiny_label(date(2026, 3, 31), 3) == "Q4 FY26"
    assert tiny_label(date(2026, 3, 31), 12) == "FY26"


# ---------------------------------------------------------------- from the filing to the page


@pytest.fixture
def filed(app):
    add(app, standard(), source_url=SOURCE.replace("test", "annual"))
    add(app, results_filing(), filing_type="quarterly_results", source_url=SOURCE)
    with app.database.session() as session:  # the list and the starter leave out synthetic reports
        session.execute(update(Report).values(is_synthetic=False))
    return app


def test_quarters_and_years_are_compared(filed):
    history = filed.company_history("INFY")
    assert history.periods("consolidated", QUARTER)[0] == NOW
    view = history.picture("consolidated", QUARTER, NOW, LAST_YEAR)
    revenue, profit, margin = (view.item(k) for k in ("revenue_from_operations", "profit_for_year", "net_margin"))
    assert (revenue.now.value, revenue.before.value, str(revenue.change)) == (330, 310, "▲ +6.5%")
    assert str(profit.change) == "▲ +20.0%" and margin.change.text.endswith("points")
    year = history.picture("consolidated", YEAR, date(2025, 3, 31), date(2024, 3, 31))
    assert str(year.item("revenue_from_operations").change) == "▲ +20.0%"


def test_a_quarter_that_was_not_printed_is_worked_out(filed):
    """April to June 2024 is the half year to September 2024 less July to September 2024."""
    figure = filed.company_history("INFY").table("consolidated", QUARTER)["revenue_from_operations"][date(2024, 6, 30)]
    assert figure.value == 600 - 310 and figure.worked_out


@pytest.mark.parametrize("total,known", [("1,200", True), ("1,500", False)])
def test_two_filings_are_combined_only_on_the_same_basis(app, total, known):
    """October to December follows from three figures of two filings, unless one was restated after a merger."""
    march = [("Revenue from operations", "320", "310", "1,200", "1,000"), ("Other income", "30", "25", "100", "80"),
             ("Total income", "350", "335", "1,300", "1,080"), ("Profit before tax", "110", "95", "400", "300"),
             ("Total tax expense", "28", "24", "100", "75"), ("Profit for the period", "82", "71", "300", "225")]
    half = [("Revenue from operations", "330", "280", "290", "610", "570", total),
            ("Other income", "30", "22", "20", "52", "42", "100"),
            ("Total income", "360", "302", "310", "662", "612", f"{int(total.replace(',', '')) + 100:,}"),
            ("Profit before tax", "120", "100", "98", "220", "195", "400"),
            ("Total tax expense", "30", "25", "25", "55", "50", "100"),
            ("Profit for the period", "90", "75", "73", "165", "145", "300")]
    columns = ("31-03-2025", "31-03-2024", "31-03-2025", "31-03-2024")
    filing = results_filing(quarterly(march, columns=columns, gap=80))
    filing.cover = "Audited financial results for the quarter and year ended March 31, 2025"
    add(app, filing, filing_type="quarterly_results")
    add(app, results_filing(quarterly(half)), filing_type="quarterly_results")
    revenue = app.company_history("INFY").table("consolidated", QUARTER)["revenue_from_operations"]
    assert revenue[date(2024, 9, 30)].value == 290 and revenue[date(2025, 3, 31)].value == 320
    assert revenue[date(2024, 6, 30)].value == 280  # both parts come from one filing
    december = revenue.get(date(2024, 12, 31))
    assert (december.value == 1200 - 570 - 320) if known else december is None


def fact(key, end, months, value, report=1, filing="quarterly_results"):
    """A stored figure with only what the comparison needs."""
    return SimpleNamespace(metric_key=key, period_end=end, months=months, value=D(value), unit="crore",
                           report_id=report, report=SimpleNamespace(id=report, filing_type=filing, period_end=end))


def test_a_quarter_that_lost_its_first_digit_is_worked_out():
    """The scan read 7,292 where the page says 17,292. The year and the other quarters show it."""
    ends = [date(2025, 6, 30), date(2025, 9, 30), date(2025, 12, 31), date(2026, 3, 31)]
    facts = [fact("revenue_from_operations", end, 3, value)
             for end, value in zip(ends, (7167, 13590, 16315, 7292), strict=True)]
    facts.append(fact("revenue_from_operations", ends[1], 6, 20757))
    row = quarters([*facts, fact("revenue_from_operations", ends[3], 12, 54364)])["revenue_from_operations"]
    assert row[ends[3]].value == 17292 and row[ends[3]].worked_out
    right = quarters([*facts, fact("revenue_from_operations", ends[3], 12, 44364)])["revenue_from_operations"]
    assert right[ends[3]].value == 7292 and not right[ends[3]].worked_out


def test_the_revenue_that_adds_up_is_preferred():
    """Ashok Leyland's annual report prints the income of its finance business on a line of its own."""
    end = date(2026, 3, 31)
    facts = [fact("revenue_from_operations", end, 12, 48314, 1, "annual_report"),
             fact("other_income", end, 12, 585, 1, "annual_report"),
             fact("total_income", end, 12, 56947, 1, "annual_report"),
             fact("revenue_from_operations", end, 12, 56362, 2), fact("other_income", end, 12, 585, 2),
             fact("total_income", end, 12, 56947, 2)]
    assert years(facts)["revenue_from_operations"][end].value == 56362


def test_the_bad_loans_of_a_bank_are_shown_for_the_group_too(app):
    rows = [("Interest earned", "3,300", "3,000", "3,100", "6,300", "6,000", "12,000"),
            ("Other income", "300", "250", "200", "550", "450", "1,000"),
            ("Total income", "3,600", "3,250", "3,300", "6,850", "6,450", "13,000"),
            ("Interest expended", "1,300", "1,200", "1,250", "2,500", "2,400", "4,900"),
            ("Operating expenses", "900", "850", "860", "1,750", "1,700", "3,400"),
            ("Net profit for the period", "900", "750", "750", "1,650", "1,450", "3,000")]
    alone = [*rows, ("Percentage of Gross NPA", "1.50", "1.55", "1.80", "1.50", "1.80", "1.60"),
             ("Percentage of Net NPA", "0.40", "0.41", "0.50", "0.40", "0.50", "0.45")]
    filing = results_filing(quarterly(alone, "Statement of Standalone Financial Results"), quarterly(rows),
                            company="HDFC Bank Limited")
    add(app, filing, "HDFCBANK", "quarterly_results")
    view = app.company_history("HDFCBANK").picture("consolidated", QUARTER, NOW, LAST_YEAR)
    bad = view.item("bank_gross_npa_pct")
    assert bad.name.endswith("(bank alone)") and bad.change.text == "-0.30 points"
    assert view.item("bank_nii_calculated").now.value == 2000


def test_the_filing_of_a_subsidiary_is_refused(app):
    """Its name and its layout look right, but its yearly figures are far from the annual report."""
    add(app, standard())
    tenth = [(name, *(f"{float(v.replace(',', '')) / 10:,.2f}" for v in values)) for name, *values in ROWS]
    with pytest.raises(InvalidDocument, match="another"):
        add(app, results_filing(quarterly(tenth)), filing_type="quarterly_results")


def test_a_question_without_a_period_gets_the_latest_one(filed):
    """The page must answer at once. The terminal and the API still ask back when a question is unclear."""
    usual = Filters("consolidated", latest=True)
    assert "FY2024–25" in filed.ask("INFY", "How did revenue change year on year?", usual).text
    quarter = filed.ask("INFY", "How did net profit change in the latest quarter?", usual)
    assert quarter.kind == "figure" and "30 Sep 2025" in quarter.text and "20.00%" in quarter.text
    assert filed.ask("INFY", "What was the revenue from operations?", Filters("consolidated")).kind == "clarify"


def test_the_list_of_companies(filed):
    rows = {r.company.symbol: r for r in filed.summaries(QUARTER)}
    assert len(rows) == 91 and rows["TCS"].now is None
    assert rows["INFY"].now == NOW and rows["INFY"].profit.change.direction == UP
    assert str({r.company.symbol: r for r in filed.summaries(QUARTER, False)}["INFY"].profit.change) == "▲ +20.0%"


def test_a_document_without_a_results_table_is_refused(app):
    with pytest.raises(InvalidDocument, match="quarter"):
        add(app, standard(statements=[]), filing_type="quarterly_results")


# ---------------------------------------------------------------- the figures that come with the app


def test_the_starter_gives_the_same_pages_without_any_pdf(filed, tmp_path):
    before = {r.company.symbol: r.profit for r in filed.summaries(QUARTER)}["INFY"]
    reports, figures = starter.save(filed.database, tmp_path / "seed" / "starter")
    assert reports == 2 and figures > 80
    other = Arthanetra(make_settings(tmp_path / "other"))
    assert starter.load(other.database, tmp_path / "seed" / "starter") == 2
    assert starter.load(other.database, tmp_path / "seed" / "starter") == 0  # a second start adds nothing
    after = {r.company.symbol: r.profit for r in other.summaries(QUARTER)}["INFY"]
    assert (after.now.value, after.before.value, after.change) == (before.now.value, before.before.value,
                                                                   before.change)
    assert after.now.fact.report.source_url == SOURCE and not list(other.settings.pdf_dir.glob("*.pdf"))
    other.close()


def test_filings_collected_on_github_reach_a_running_app(filed, tmp_path):
    folder, asked = tmp_path / "online", []
    app = Arthanetra(make_settings(tmp_path / "other"))
    starter.save(filed.database, folder)
    settings = make_settings(tmp_path, starter_url="https://raw.githubusercontent.com/a/b")

    def fetch(url, target, _settings, **_):
        asked.append(url.rsplit("/", 1)[-1])
        target.write_bytes((folder / asked[-1]).read_bytes())

    figures = (folder / "figures.csv").read_text("utf-8")
    (folder / "figures.csv").write_text(figures.splitlines()[0] + "\n", "utf-8")
    assert starter.update(app.database, settings, fetch) == 0  # the list was newer than the figures: wait
    (folder / "figures.csv").write_text(figures, "utf-8")
    assert starter.update(app.database, settings, fetch) == 2 and app.company_history("INFY").scopes(QUARTER)
    asked.clear()
    assert starter.update(app.database, settings, fetch) == 0
    assert asked == ["events.csv", "bulletins.csv", "reports.csv"]
    app.close()


def test_the_pdf_is_fetched_when_a_page_is_wanted(filed, monkeypatch):
    report = next(r for r in filed.reports("INFY") if r.filing_type == "quarterly_results")
    stored = filed.stored_pdf(report)
    good = stored.read_bytes()
    stored.unlink()
    monkeypatch.setattr("arthanetra.service.download_report", lambda url, target, settings: target.write_bytes(b"x"))
    with pytest.raises(InvalidDocument, match="no longer"):
        filed.stored_pdf(report)
    monkeypatch.setattr("arthanetra.service.download_report", lambda url, target, settings: target.write_bytes(good))
    assert filed.stored_pdf(report).read_bytes() == good


def test_both_folders_of_bse_are_tried(tmp_path):
    asked = []

    def fetch(url, target, settings):
        asked.append(url)
        if "AttachLive" in url:
            raise BlockedSource("404")

    download_report(SOURCE, tmp_path / "x.pdf", make_settings(tmp_path), fetch)
    assert asked == [SOURCE, SOURCE.replace("AttachLive", "AttachHis")]


# ---------------------------------------------------------------- automatic fetching

FEED = f"""<?xml version="1.0"?><rss><channel>
<item><scripcode>500209</scripcode><description>Outcome of Board Meeting</description><link>{SOURCE}</link>
 <pubdate>16-Oct-2025 16:01:02</pubdate></item>
<item><scripcode>500209</scripcode><description>Newspaper advertisement of financial results</description>
 <link>https://www.bseindia.com/n.pdf</link></item>
<item><scripcode>1</scripcode><description>Financial results</description><link>https://www.bseindia.com/o.pdf</link>
</item></channel></rss>""".encode()


def test_the_feed_gives_only_results_of_listed_companies():
    found = feeds.read_feed(FEED, {"500209": "INFY"})
    assert [(f.symbol, f.url, f.published_on) for f in found] == [("INFY", SOURCE, date(2025, 10, 16))]
    assert feeds.read_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>', {}) == []


def test_new_results_are_read_once(app):
    filing = feeds.read_feed(FEED, {"500209": "INFY"})[0]
    calls = []

    def fetch(url, target, settings):
        calls.append(url)
        target.write_bytes(build(results_filing()))

    empty = replace(filing, url=SOURCE + "2")
    for _ in range(2):
        found = list(feeds.import_filings(app.importer, app.database, [filing, empty], fetch))
    assert found == [] and calls == [filing.url, empty.url]
    assert app.company_history("INFY").periods("consolidated", QUARTER)[0] == NOW


def test_a_filing_that_could_not_be_downloaded_is_tried_again(app):
    filing = feeds.read_feed(FEED, {"500209": "INFY"})[0]
    answers = [BlockedSource("BSE is busy."), None]

    def fetch(url, target, settings):
        if problem := answers.pop(0):
            raise problem
        target.write_bytes(build(results_filing()))

    rounds = [[status for _, status in feeds.import_filings(app.importer, app.database, [filing], fetch)]
              for _ in range(3)]
    assert rounds == [["not downloaded"], ["imported"], []]


def test_a_filing_that_came_with_the_app_is_not_downloaded_again(app):
    add(app, results_filing(), filing_type="quarterly_results", source_url=SOURCE.replace("AttachLive", "AttachHis"))
    filing = feeds.Filing("INFY", SOURCE, "Results", None)
    assert list(feeds.import_filings(app.importer, app.database, [filing], fetch=None)) == []


@pytest.mark.parametrize("status,bulletins,saved", [("imported", 0, 1), ("failed", 0, 0), ("failed", 1, 1),
                                                    ("imported", BlockedSource("BSE is away"), 1)])
def test_the_collecting_job_saves_only_what_is_new(tmp_path, monkeypatch, status, bulletins, saved):
    filing = feeds.Filing("INFY", SOURCE, "Results", None)
    skipped, calls = [], []

    def update_events():
        if isinstance(bulletins, Exception):
            raise bulletins
        return bulletins

    versions = iter(range(9))
    service = SimpleNamespace(load_starter=lambda: 0, fetch_new_results=lambda: iter([(filing, status)]),
                              update_events=update_events,
                              version=lambda: next(versions) if status == "imported" else 0,
                              skip_filings=skipped.append, settings=SimpleNamespace(var_dir=tmp_path))
    monkeypatch.setattr(cli, "_service", lambda: service)
    monkeypatch.setattr(cli, "cmd_save_starter", lambda _args: calls.append(1) or 0)
    assert cli.main(["collect"]) == cli.main(["collect"]) == 0 and len(calls) == 2 * saved
    assert skipped == [[], [] if status == "imported" else [SOURCE]]


def test_a_scan_is_not_read_without_ocr(app, monkeypatch):
    """The hidden text of a scanned Infosys filing gave the group's revenue to the company alone."""
    from arthanetra import ingest
    from arthanetra.extraction.model import EMBEDDED_OCR

    def scanned(path, settings):
        pages = read_pdf(path, settings)
        for page in pages:
            page.method = EMBEDDED_OCR
        return pages

    monkeypatch.setattr(ingest, "read_pdf", scanned)
    with pytest.raises(NotAvailable, match="scan"):
        add(app, results_filing(), filing_type="quarterly_results")


def test_new_results_appear_without_a_restart(library, monkeypatch):
    """Found on the first day online: Streamlit had kept the figures of the first visit."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from arthanetra.ui import pages, shared
    monkeypatch.setattr(shared, "service", lambda: library)
    monkeypatch.setattr(pages, "service", lambda: library)
    st.cache_data.clear()
    home = AppTest.from_string("from arthanetra.ui import pages\npages.home()\n", default_timeout=30).run()

    def company() -> list[str]:
        page = AppTest.from_string("from arthanetra.ui import pages\npages.company()\n", default_timeout=30)
        page.query_params["company"] = "INFY"
        page.run()
        assert not page.exception
        return [heading.value for heading in page.subheader]

    def period() -> str:
        table = home.dataframe[0].value
        return table[table["Company"] == "Infosys"]["Period"].item()

    assert period() == "No results yet" and "Q2 FY26 against Q2 FY25" not in company()
    filing = feeds.Filing("INFY", SOURCE, "Results", NOW)
    fetch = lambda url, target, settings: target.write_bytes(build(results_filing()))  # noqa: E731
    assert [s for _, s in feeds.import_filings(library.importer, library.database, [filing], fetch)] == ["imported"]
    with library.database.session() as session:
        session.execute(update(Report).values(is_synthetic=False))  # the list leaves out invented reports
    home.run()
    assert period() == "Q2 FY26" and "Q2 FY26 against Q2 FY25" in company()


def test_a_failed_round_is_said_and_does_not_stop_the_app(app, monkeypatch):
    def refuse():
        raise BlockedSource("BSE is busy.")

    monkeypatch.setattr(app, "fetch_new_results", refuse)
    monkeypatch.setattr(app, "update_prices", lambda: iter(()))
    worker = Updater(app)
    worker.run_once()
    assert "BSE is busy." in worker.text


def test_the_library_is_empty_without_a_starter(tmp_path):
    database = Database(tmp_path / "a.db")
    database.create()
    assert starter.load(database, tmp_path) == 0
    database.close()
