"""Coming events: result dates and dividend record dates from BSE's Daily Bulletin and announcements feed."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from arthanetra import events, starter
from arthanetra.db import Bulletin, Report
from arthanetra.errors import NotThere
from arthanetra.events import CALLED_OFF, DECISION, DIVIDEND, MAY_BE_DECLARED, RESULTS, Found
from arthanetra.market import scrip_codes
from arthanetra.service import Arthanetra
from tests.conftest import make_settings

URL = "https://www.bseindia.com/downloads/UploadDocs/Notices/Attach/bu291226$a.pdf"
CODES = {"532540": "TCS", "500209": "INFY", "530965": "IOC", "500180": "HDFCBANK", "532155": "GAIL",
         "533096": "ADANIPOWER", "540065": "RBLBANK"}
DAY = date(2026, 12, 29)
# Lines as they are printed in the bulletins of August and December 2026.
BULLETIN = """
500209 Infosys Limited 01/01/2027 this line comes before the first table
BOOK-CLOSURE/RECORD DATE/DIVIDEND Page No: 1
------------------------------------------------
975501 Adani Airport Holdings Limited RD 1 28/02/2027 Priv. placed Non Conv Deb Redemption o
& Payment of Interim Dividend
530965 Indian Oil Corporation Ltd. RD 1 30/12/2026 Equity Rs.3.0000 per share(30%)Interim
Dividend
532540 Tata Consultancy Services Ltd. RD 1 16/01/2027 Equity Third Interim
Dividend
540065 RBL Bank Limited RD 1 14/08/2026 01/10/2026 Equity Rs.1.3750 per share(10%)Final
Dividend
500180 HDFC Bank Ltd RD 1 28/01/2027 Priv. placed Non Conv Deb Payment of Interest
BOARD MEETINGS Page No: 4
532540 Tata Consultancy Services Ltd. 12/01/2027 Quarterly Results
& Interim Dividend
500209 Infosys Limited 13/01/2027 Quarterly Results
543415 Anand Rathi Wealth Limited 07/01/2027 Quarterly Results
& Interim Dividend
533096 Adani Power Limited 20/01/2027 Quarterly Results
(Revised)
532155 Gail (India) Ltd. 16/01/2027 Interim Dividend
500180 HDFC Bank Ltd 05/01/2027 Preferential Issue of shares
BOARD DECISION Page No: 5
500180 HDFC Bank Ltd 09/01/2027 Quarterly Results
""".strip().splitlines()


def found(symbol="TCS", kind=RESULTS, day=date(2027, 1, 12), announced=DAY, **more) -> Found:
    return Found(symbol, kind, day, announced, URL, **more)


def stored(service: Arthanetra, *batches) -> list[tuple]:
    for batch in batches:
        with service.database.session() as session:
            events.store(session, batch)
    with service.database.session() as session:
        return [(c.symbol, e.kind, e.day, e.amount, e.detail) for c, e in events.coming(session, date(2026, 12, 29))]


def test_a_bulletin_gives_results_and_dividends_of_our_companies_only():
    read = {(e.symbol, e.kind): (e.day, e.amount, e.detail) for e in events.read_bulletin(BULLETIN, CODES, DAY, URL)}
    assert read == {
        ("IOC", DIVIDEND): (date(2026, 12, 30), "3.00", "Interim dividend"),
        ("TCS", DIVIDEND): (date(2027, 1, 16), "", "Third interim dividend"),
        ("RBLBANK", DIVIDEND): (date(2026, 8, 14), "1.375", "Final dividend"),
        ("TCS", RESULTS): (date(2027, 1, 12), "", MAY_BE_DECLARED),
        ("INFY", RESULTS): (date(2027, 1, 13), "", ""),
        ("ADANIPOWER", RESULTS): (date(2027, 1, 20), "", ""),
        ("GAIL", DECISION): (date(2027, 1, 16), "", MAY_BE_DECLARED)}


def meeting(words: str, day="29/12/2026") -> list[Found]:
    lines = ["BOARD MEETINGS", f"532540 Tata Consultancy Services Ltd. {day}", *words.splitlines()]
    return events.read_bulletin(lines, CODES, DAY, URL)


def test_a_moved_or_cancelled_meeting_corrects_the_one_that_is_known(app):
    first = [found()]
    moved = meeting("(Revised)\nThe Board Meeting to be held on 12/01/2027 has been revised to 14/01/2027",
                    "14/01/2027")
    assert stored(app, moved) == []  # nobody knows what this meeting is about
    assert stored(app, first, moved, moved) == [("TCS", RESULTS, date(2027, 1, 14), "", "")]
    cancelled = meeting("(Cancelled)\nThe Board Meeting to be held on 14/01/2027 Stands Cancelled.", "14/01/2027")
    assert stored(app, cancelled) == []
    with app.database.session() as session:
        assert "TCS" in [c.symbol for c in events.season(session, DAY).undated]
    assert stored(app, [found(day=date(2027, 1, 14), announced=date(2026, 12, 30))]) == [
        ("TCS", RESULTS, date(2027, 1, 14), "", "")]


def test_a_cancelled_share_issue_is_not_a_cancelled_meeting():
    event, = meeting("Quarterly Results\nCancellation of 1,35,24,000 shares, and a postponed share issue")
    assert event.kind == RESULTS and event.detail == ""


def test_the_latest_announcement_wins_in_any_order(app):
    old, new = found(announced=date(2026, 12, 20)), found(day=date(2027, 1, 15))
    assert stored(app, [new], [old]) == [("TCS", RESULTS, date(2027, 1, 15), "", "")]


def test_the_amount_of_a_dividend_is_added_when_it_is_known(app):
    day = date(2027, 1, 16)
    first = found(kind=DIVIDEND, day=day, detail="Third interim dividend", announced=date(2026, 12, 23))
    later = found(kind=DIVIDEND, day=day, detail="Interim dividend", amount="11.00", announced=date(2027, 1, 12))
    special = found(kind=DIVIDEND, day=day, detail="Special dividend", amount="46.00", announced=date(2027, 1, 12))
    assert sorted(stored(app, [first], [later, special], [first, later])) == [
        ("TCS", DIVIDEND, day, "11.00", "Third interim dividend"), ("TCS", DIVIDEND, day, "46.00", "Special dividend")]


def feed(*descriptions: str) -> bytes:
    items = "".join(f"<item><title>TCS</title><link>https://www.bseindia.com/x.pdf</link><description>{d}</description>"
                    "<pubdate>29-DEC-2026 18:00:00</pubdate><scripcode>532540</scripcode></item>" for d in descriptions)
    return f"<rss><channel>{items}</channel></rss>".encode()


def test_the_announcements_feed_names_board_meetings():
    start = "Tata Consultancy Services Ltdhas informed BSE that the meeting of the Board of Directors of the Company is"
    event, = events.read_meetings(feed(
        f"{start} scheduled on 12/01/2027 ,inter alia, to consider and approve Financial Results and interim dividend",
        f"{start} scheduled on 13/01/2027 ,inter alia, to consider and approve a share issue",
        "The board meeting of 12/01/2027 ended at 6 PM"), CODES)
    assert (event.kind, event.day, event.detail, event.announced_on) == (
        RESULTS, date(2027, 1, 12), MAY_BE_DECLARED, DAY)
    assert events.read_meetings(b"<!DOCTYPE a [<!ENTITY b 'c'>]><rss/>", CODES) == []


@pytest.mark.parametrize("day,quarter,last", [
    (date(2027, 1, 12), date(2026, 12, 31), date(2027, 2, 14)),
    (date(2027, 5, 9), date(2027, 3, 31), date(2027, 5, 30)),
    (date(2026, 7, 20), date(2026, 6, 30), date(2026, 8, 14))])
def test_the_quarter_and_its_deadline(day, quarter, last):
    assert events.quarter_before(day) == quarter and events.last_day_for_results(quarter) == last


def test_the_ex_date_of_a_weekend_is_the_friday():
    assert events.ex_date(date(2027, 1, 16)) == events.ex_date(date(2027, 1, 17)) == date(2027, 1, 15)
    assert events.ex_date(date(2026, 12, 30)) == date(2026, 12, 30)


def test_companies_without_a_date_are_named(library):
    with library.database.session() as session:
        events.store(session, [found()])
        session.scalars(select(Report)).first().period_end = date(2026, 12, 31)  # Infosys has published
        season = events.season(session, date(2026, 12, 30))
        undated = {c.symbol for c in season.undated}
    assert season.quarter == date(2026, 12, 31) and season.last_day == date(2027, 2, 14)
    assert len(undated) == 88 and not undated & {"TCS", "INFY", "BSE"}


# ---------------------------------------------------------------- finding the bulletin


class Site:
    """BSE's notices of a few days, with the bulletin at the given number."""

    def __init__(self, days: dict[date, tuple[int, int]], monkeypatch):
        self.days, self.asked = days, []
        monkeypatch.setattr(events, "read_lines", lambda path, _settings, _most: path.read_text().splitlines())
        monkeypatch.setattr(events, "read_links", lambda path, _settings: ["https://www.bseindia.com/", URL])

    def fetch(self, url, target, _settings, **_):
        self.asked.append(url)
        if url == events.NOTICES:
            links = [events.NOTICE.format(day, number) for day, (_, number) in self.days.items()]
            items = "".join(f"<item><title>Daily Bulletin</title><link>{link}</link></item>" for link in links)
            target.write_bytes(b"\xef\xbb\xbf" + f"<?xml version='1.0'?><rss>{items}</rss>".encode())
            return
        if url == URL:
            target.write_text("\n".join(BULLETIN))
            return
        for day, (count, bulletin) in self.days.items():
            for number in range(1, count + 1):
                if url == events.NOTICE.format(day, number):
                    target.write_text("Daily Bulletin" if number == bulletin else "Listing of new shares")
                    return
        raise NotThere("404")


def test_an_earlier_bulletin_is_found_by_halving(tmp_path, monkeypatch):
    site = Site({DAY: (55, 54)}, monkeypatch)
    assert events.find_bulletin(DAY, make_settings(tmp_path), site.fetch) == URL and len(site.asked) < 16
    assert events.find_bulletin(date(2026, 12, 25), make_settings(tmp_path), site.fetch) is None  # a holiday


def test_missed_days_are_read_later_and_only_once(app, monkeypatch):
    monday, tuesday = date(2026, 12, 28), DAY
    site = Site({monday: (3, 3)}, monkeypatch)
    codes = scrip_codes(app.settings.seed_dir)
    # The four working days before Monday have no notices, and the bulletin of today (Tuesday) is not out yet.
    assert events.update_bulletins(app.database, app.settings, codes, tuesday, site.fetch) == 5
    assert "IOC" in [symbol for symbol, *_ in stored(app)]
    site.days[tuesday] = (9, 8)
    assert events.update_bulletins(app.database, app.settings, codes, tuesday, site.fetch) == 1
    site.asked.clear()
    assert events.update_bulletins(app.database, app.settings, codes, tuesday, site.fetch) == 0 and not site.asked
    with app.database.session() as session:
        days = {b.day: b.source_url for b in session.scalars(select(Bulletin))}
    assert days[tuesday] == URL and days[date(2026, 12, 25)] == "" and len(days) == 6


# ---------------------------------------------------------------- other copies of the app


def test_events_reach_the_other_copies(app, tmp_path):
    read = events.read_bulletin(BULLETIN, CODES, DAY, URL)
    here = stored(app, read)
    with app.database.session() as session:
        session.add(Bulletin(day=DAY, source_url=URL))
    folder = tmp_path / "online"
    starter.save(app.database, folder)
    other = Arthanetra(make_settings(tmp_path / "other"))
    before = other.version()
    settings = make_settings(tmp_path, starter_url="https://raw.githubusercontent.com/a/b")

    def fetch(url, target, _settings, **_):
        target.write_bytes((folder / url.rsplit("/", 1)[-1]).read_bytes())

    assert starter.update(other.database, settings, fetch) == 0  # no new filings, but the events are here
    assert stored(other) == here and len(here) == 6 and other.version() != before
    after = other.version()
    starter.update(other.database, settings, fetch)
    assert other.version() == after  # nothing new: the pages stay as they are
    other.close()


def test_a_called_off_event_is_called_off_everywhere(app, tmp_path):
    stored(app, [found()], [found(detail=CALLED_OFF, moved_from=date(2027, 1, 12))])
    with app.database.session() as session:
        events.save(session, tmp_path)
    other = Arthanetra(make_settings(tmp_path / "other"))
    stored(other, [found()])
    with other.database.session() as session:
        assert events.load(session, tmp_path) == 1
    assert stored(other) == []
    other.close()
