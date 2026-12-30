"""A new annual report arrives by itself: which announcements count, what is refused, and what it changes."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select, update

from arthanetra import feeds, ingest, starter
from arthanetra.db import BatchItem, Company, Fact, Report
from arthanetra.errors import TooLarge
from arthanetra.fetch import download_report
from arthanetra.picture import YEAR
from arthanetra.qa import Filters
from arthanetra.service import Arthanetra
from tests.conftest import make_settings
from tests.factory import BALANCE, CASH, INCOME, Statement, build, results_filing, standard

URL = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/new-report.pdf"
COLUMNS = ("March 31, 2026", "March 31, 2025")
GOOD_NEWS = ("Demand", "Revenue growth was strong because demand from clients in Europe improved during the year. "
             "The new Mysuru campus opened in March and it already has six hundred engineers.")


@pytest.fixture(autouse=True)
def short_reports(monkeypatch):
    monkeypatch.setattr(ingest, "SHORTEST_ANNUAL_REPORT", 4)


def next_year(rows, **changes):
    """The rows of the report for March 2026: its older column is the newer one of the stored report."""
    return [(label, changes.get(label.split()[0], new), new) for label, new, _ in rows]


def new_report(income=None, company="Infosys Limited"):
    return standard(company, cover="Annual Report 2025-26", notes=[GOOD_NEWS], statements=[
        Statement("Consolidated Statement of Profit and Loss", income or next_year(
            INCOME, Revenue="1,500", Total="1,600"), columns=COLUMNS),
        Statement("Consolidated Balance Sheet", next_year(BALANCE), columns=COLUMNS, span="As at"),
        Statement("Consolidated Statement of Cash Flows", next_year(CASH), columns=COLUMNS)])


def arrive(app, report, symbol="INFY", url=URL, kind="annual_report"):
    """What happens when BSE's feed names a filing. Returns its status and the reason."""
    filing = feeds.Filing(symbol, url, "Annual Report", date(2026, 6, 20), kind)
    found = feeds.import_filings(app.importer, app.database, [filing],
                                 lambda _url, target, _settings: target.write_bytes(build(report)))
    status = [status for _, status in found]
    with app.database.session() as session:
        return status, session.scalar(select(BatchItem.detail).where(BatchItem.source_url == url))


def count_reports(app) -> int:
    with app.database.session() as session:
        return session.scalar(select(func.count(Report.id)))


@pytest.mark.parametrize("title,kind", [
    ("Integrated Annual Report under Regulation 34(1) of the SEBI Listing Regulations", "annual_report"),
    ("Reg. 34 (1) Annual Report.", "annual_report"),
    ("Notice Of The 41St Annual General Meeting (''AGM'') Of The Company For FY 2024-25", "annual_report"),
    ("Annual Report for the year ended March 31, 2026 with audited accounts and Notice of AGM", "annual_report"),
    ("Audited financial results for the year, and the date of the annual report", "quarterly_results"),
    ("Newspaper advertisement: dispatch of the Annual Report", None),
    ("Corrigendum to the Annual Report 2025-26", None),
    ("Letter to shareholders with the web-link of the Annual Report", None),
    ("Annual Secretarial Compliance Report", None),
    ("Proceedings of the Annual General Meeting", None),
    ("Closure of Trading Window", None),
])
def test_what_an_announcement_may_hold(title, kind):
    assert feeds.filing_type_of(title) == kind


@pytest.mark.parametrize("title,day,found", [
    ("General Update", "20-Jun-2026", True), ("", "20-Jun-2026", True), ("General Update", "20-Jan-2026", False),
    ("Closure of Trading Window", "20-Jun-2026", False)])
def test_an_unclear_announcement_is_looked_at_only_until_the_report_is_there(library, title, day, found):
    feed = (f'<?xml version="1.0"?><rss><item><scripcode>500209</scripcode><description>{title}</description>'
            f"<link>{URL}</link><pubdate>{day} 10:00:00</pubdate></item></rss>").encode()
    filings = feeds.read_feed(feed, {"500209": "INFY"})
    assert [(f.filing_type, f.certain) for f in filings] == ([("annual_report", False)] if found else [])
    if found:
        assert arrive(library, new_report())[0] == ["imported"]
        filings[0].url += "?2"
        assert list(feeds.import_filings(library.importer, library.database, filings, fetch=None)) == []


def test_a_new_annual_report_replaces_the_text_of_the_old_one(library):
    before = library.report_tone("INFY").report.period_end
    assert arrive(library, new_report()) == (["imported"], "Annual report")
    assert before == date(2025, 3, 31) and library.report_tone("INFY").report.period_end == date(2026, 3, 31)
    assert library.company_history("INFY").periods("consolidated", YEAR)[0] == date(2026, 3, 31)
    answer = library.ask("INFY", "What does the report say about demand from clients in Europe?", Filters())
    assert "Europe" in answer.text and answer.citations[0].report_id != 1


@pytest.mark.parametrize("report,reason", [
    (lambda: standard(statements=[], notes=[GOOD_NEWS], cover="Notice of the Annual General Meeting"),
     "too short"),
    (lambda: standard(statements=[], notes=[GOOD_NEWS] * 9, cover="Code of conduct"),
     "No annual report with financial statements"),
    (standard, "already stored"),
    (lambda: new_report(company="Tata Consultancy Services Limited"), "Infosys is not named"),
])
def test_other_documents_are_refused_and_not_read_again(library, report, reason):
    stored = count_reports(library)
    status, detail = arrive(library, report())
    assert status == ["failed"] and reason in detail
    assert count_reports(library) == stored and arrive(library, report())[0] == []


def test_a_report_with_the_figures_of_another_company_is_refused(library):
    """A subsidiary with nearly the same name passes the check of the name."""
    def small(rows):
        return [(label, "7", "8") for label, *_ in rows]

    other = new_report()
    for statement in other.statements:
        statement.rows = small(statement.rows)
    status, detail = arrive(library, other)
    assert status == ["failed"] and "probably the report of another one" in detail


@pytest.mark.parametrize("filed,waits", [(None, True), ("-400", False), ("-40", True)])
def test_a_row_that_does_not_fit_the_earlier_filings_waits(library, filed, waits):
    """1,050 was spent on investments in the year to March 2025, but this report prints 90 for that year."""
    if filed:  # the results for March 2026 came first, and they decide
        with library.database.session() as session:
            old = session.scalar(select(Fact).join(Report).join(Company).where(
                Company.symbol == "INFY", Fact.metric_key == "cash_flow_investing", Fact.value == -1050))
            copy = {c.name: getattr(old, c.name) for c in Fact.__table__.columns if c.name != "id"}
            session.add(Fact(**{**copy, "period_end": date(2026, 3, 31), "value": D(filed)}))
    new = new_report()
    new.statements[2].rows[1] = ("Net cash used in investing activities", "(400)", "(90)")
    assert arrive(library, new)[0] == ["imported"]
    report = library.report_tone("INFY").report
    waiting = {f.metric_key for f in library.report_facts(report.id) if f.review_status == "needs_review"}
    assert waiting == ({"cash_flow_investing"} if waits else set())


def test_a_file_that_is_too_large_is_not_fetched_again(library, tmp_path):
    asked = []

    def fetch(url, target, settings):
        asked.append(url)
        raise TooLarge("The file is larger than the 60 MB limit.")

    with pytest.raises(TooLarge):  # the other folder of BSE has the same file
        download_report(URL, tmp_path / "a.pdf", library.settings, fetch)
    filing = feeds.Filing("INFY", URL, "Annual Report", None, "annual_report")
    rounds = [[s for _, s in feeds.import_filings(library.importer, library.database, [filing], fetch)]
              for _ in range(2)]
    assert rounds == [["failed"], []] and len(asked) == 2


def test_the_tone_of_a_new_report_reaches_the_other_copies(library, tmp_path, monkeypatch):
    from arthanetra import service

    filing = feeds.Filing("INFY", URL, "Annual Report", date(2026, 6, 20), "annual_report")
    monkeypatch.setattr(service, "fetch_feed", lambda _settings: b"<rss/>")
    monkeypatch.setattr(service, "read_feed", lambda _feed, _codes: [filing])
    monkeypatch.setattr(feeds, "download_report", None)
    monkeypatch.setattr(service, "import_filings", lambda importer, database, filings: feeds.import_filings(
        importer, database, filings, lambda _url, target, _settings: target.write_bytes(build(new_report()))))
    assert [status for _, status in library.fetch_new_results()] == ["imported"]
    with library.database.session() as session:
        session.execute(update(Report).values(is_synthetic=False))
    starter.save(library.database, tmp_path / "online")
    other = Arthanetra(make_settings(tmp_path / "other"))
    assert starter.load(other.database, tmp_path / "online") == 1
    tone = other.report_tone("INFY")
    assert tone.report.period_end == date(2026, 3, 31) and tone.total and not other.has_text("INFY")
    other.close()


def test_a_second_filing_for_a_quarter_is_refused(library):
    """Setting it aside would keep the copy that GitHub collected from being added."""
    first = arrive(library, results_filing(), kind="quarterly_results")[0]
    again = results_filing()
    again.notes = [GOOD_NEWS]
    status, detail = arrive(library, again, url=URL + "?2", kind="quarterly_results")
    assert (first, status) == (["imported"], ["failed"]) and "already covers this period" in detail
