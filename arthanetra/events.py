"""Coming events: the days on which companies publish results, and the record dates of dividends.

Companies must tell BSE about both in advance. BSE prints them every trading evening in its Daily
Bulletin, one line for each company that announced something that day. A bulletin stays available, so
a day that was missed is read later. The announcements feed names board meetings a few hours earlier.
"""

from __future__ import annotations

import csv
import re
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .db import Bulletin, Company, Database, Event, Report, now
from .errors import NotThere
from .extraction.reader import read_lines, read_links
from .fetch import download

RESULTS, DIVIDEND, DECISION = "results", "dividend", "decision"
NOTICES = "https://www.bseindia.com/data/xml/notices.xml"
NOTICE = "https://www.bseindia.com/downloads/UploadDocs/Notices/{0:%Y%m%d}-{1}/{0:%Y%m%d}-{1}.pdf"
CATCH_UP = 7  # days
MAY_BE_DECLARED = "A dividend may be declared"
CALLED_OFF = "Called off"
COLUMNS = ["symbol", "kind", "day", "amount", "detail", "announced_on", "source_url"]

_DATE = r"(\d\d/\d\d/\d{4})"
_MEETING = re.compile(rf"^(\d{{6}}) .*? {_DATE}\b(.*)$")
_RECORD = re.compile(rf"^(\d{{6}}) .*? (?:RD|BC) \d {_DATE}\b(.*)$")
_MOVED = re.compile(rf"to be held on {_DATE} has been revised to {_DATE}", re.I)
_CANCELLED = re.compile(r"\((?:cancelled|postponed)\)|stands? (?:cancelled|postponed)", re.I)
_FEED = re.compile(rf"meeting of the board of directors.{{0,60}}? scheduled on {_DATE}(.*)", re.I | re.S)
_AMOUNT = re.compile(r"Rs\.? ?(\d+(?:\.\d+)?) per share", re.I)
_NAME = re.compile(r"((?:first|second|third|fourth|fifth|final|interim|special)(?:[ &,]+(?:and )?(?:interim|final|"
                   r"special))*) dividend", re.I)


@dataclass(frozen=True)
class Found:
    symbol: str
    kind: str  # empty when the words only say that a meeting was moved or cancelled
    day: date
    announced_on: date
    source_url: str
    amount: str = ""  # rupees per share
    detail: str = ""
    moved_from: date | None = None


def _day(text: str) -> date:
    return datetime.strptime(text, "%d/%m/%Y").date()


def quarter_before(day: date) -> date:
    """The end of the last quarter that was over on this day: results of 12 January are for December."""
    first = date(day.year, (day.month - 1) // 3 * 3 + 1, 1)
    return first - timedelta(days=1)


def last_day_for_results(quarter: date) -> date:
    """SEBI allows 45 days after a quarter, and 60 days after the financial year."""
    return quarter + timedelta(days=60 if quarter.month == 3 else 45)


def ex_date(record: date) -> date:
    """The first day on which a buyer is too late for the dividend. Shares arrive one trading day after they are
    bought, so this is the record date, or the trading day before a weekend. Holidays are not known here."""
    return record - timedelta(days=max(0, record.weekday() - 4))


# ---------------------------------------------------------------- reading


def read_bulletin(lines: list[str], codes: dict[str, str], published: date, url: str) -> list[Found]:
    found: list[Found] = []
    pattern, entries = None, []
    for line in lines:
        if "RECORD DATE/DIVIDEND" in line:
            pattern = _RECORD
        elif "BOARD MEETINGS" in line:
            pattern = _MEETING
        elif "BOARD DECISION" in line:
            break
        elif pattern and (start := pattern.match(line)):
            entries.append([pattern, start, start[3]])
        elif re.match(r"\d{6} ", line) or line.startswith("---"):
            entries.append(None)  # the text under it does not belong to the entry before
        elif entries and entries[-1]:
            entries[-1][2] += " " + line
    for kind, start, words in filter(None, entries):
        if symbol := codes.get(start[1]):
            make = _dividend if kind is _RECORD else _meeting
            if event := make(symbol, _day(start[2]), " ".join(words.split()), published, url):
                found.append(event)
    return found


def _dividend(symbol: str, day: date, words: str, published: date, url: str) -> Found | None:
    if "dividend" not in words.lower():
        return None
    name, amount = _NAME.search(words), _AMOUNT.search(words)
    title = f"{name[1] if name else ''} dividend".strip().capitalize()
    return Found(symbol, DIVIDEND, day, published, url, _rupees(amount[1]) if amount else "", title)


def _rupees(printed: str) -> str:
    """"3.0000" becomes "3.00", and "1.3750" becomes "1.375"."""
    whole, _, part = printed.partition(".")
    return f"{whole}.{part.rstrip('0').ljust(2, '0')}"


def _meeting(symbol: str, day: date, words: str, published: date, url: str) -> Found | None:
    moved = _day(m[1]) if (m := _MOVED.search(words)) else None
    dividend, results = re.search(r"\bdividend", words, re.I), re.search(r"\bresults?\b", words, re.I)
    kind = RESULTS if results else DECISION if dividend else ""
    if _CANCELLED.search(words):
        return Found(symbol, kind, day, published, url, detail=CALLED_OFF, moved_from=day)
    if not (kind or moved):
        return None  # a meeting about something else
    return Found(symbol, kind, day, published, url, detail=MAY_BE_DECLARED if dividend else "", moved_from=moved)


def read_meetings(feed: bytes, codes: dict[str, str]) -> list[Found]:
    """Board meetings in the announcements feed, where BSE words the date itself."""
    if b"<!DOCTYPE" in feed or b"<!ENTITY" in feed:
        return []
    found = []
    for item in ElementTree.fromstring(feed).iter("item"):
        text = {child.tag.lower(): (child.text or "").strip() for child in item}
        symbol, meeting = codes.get(text.get("scripcode", "")), _FEED.search(text.get("description", ""))
        if symbol and meeting:
            published = datetime.strptime(text["pubdate"][:11], "%d-%b-%Y").date()
            if event := _meeting(symbol, _day(meeting[1]), " ".join(meeting[2].split()), published, text["link"]):
                found.append(event)
    return found[::-1]


# ---------------------------------------------------------------- the Daily Bulletin of a day


def update_bulletins(database: Database, settings: Settings, codes: dict[str, str], today: date,
                     fetch: Callable = download) -> int:
    """Read the bulletins of the last days that were not read yet. Returns how many days were added."""
    with database.session() as session:
        known = set(session.scalars(select(Bulletin.day)))
    days = [today - timedelta(days=n) for n in range(CATCH_UP, -1, -1)]
    days = [d for d in days if d.weekday() < 5 and d not in known]
    added = 0
    for day in days:
        url = _listed_today(day, settings, fetch) if day == today else find_bulletin(day, settings, fetch)
        if url is None and day >= today - timedelta(days=1):
            continue  # it may still come
        events = _read(url, day, codes, settings, fetch) if url else []
        with database.session() as session:
            store(session, events)
            session.add(Bulletin(day=day, source_url=url or ""))  # an empty address: a holiday
        added += 1
    return added


def _read(url: str, day: date, codes: dict[str, str], settings: Settings, fetch: Callable) -> list[Found]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bulletin.pdf"
        fetch(url, path, settings)
        return read_bulletin(read_lines(path, settings, 60), codes, day, url)


def _attached(notice: Path, settings: Settings) -> str | None:
    """The address of the bulletin, if this notice is the one that announces it."""
    if not any("Daily Bulletin" in line for line in read_lines(notice, settings, 1)):
        return None
    return next((link for link in read_links(notice, settings) if "/Attach/bu" in link), None)


def _listed_today(day: date, settings: Settings, fetch: Callable) -> str | None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "notices.xml"
        fetch(NOTICES, path, settings, starts_with=b"<?xml", kind="feed")
        data = path.read_bytes()
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            return None
        for item in ElementTree.fromstring(data.lstrip(b"\xef\xbb\xbf")).iter("item"):
            link = item.findtext("link") or ""
            if (item.findtext("title") or "").strip() == "Daily Bulletin" and f"/{day:%Y%m%d}-" in link:
                fetch(link, Path(folder) / "notice.pdf", settings)
                return _attached(Path(folder) / "notice.pdf", settings)
    return None


def find_bulletin(day: date, settings: Settings, fetch: Callable = download) -> str | None:
    """Look up the notice of an earlier day. BSE numbers its notices from 1 every day, and the bulletin is
    among the last ones, so the last number is found first, by halving."""
    with tempfile.TemporaryDirectory() as folder:
        def notice(number: int) -> Path | None:
            path = Path(folder) / f"{number}.pdf"
            if not path.exists():
                try:
                    fetch(NOTICE.format(day, number), path, settings)
                except NotThere:
                    return None
            return path

        there, beyond = 0, 1
        while notice(beyond):
            there, beyond = beyond, beyond * 2
        while beyond - there > 1:
            middle = (there + beyond) // 2
            there, beyond = (middle, beyond) if notice(middle) else (there, middle)
        for number in range(there, max(0, there - 25), -1):
            if (path := notice(number)) and (url := _attached(path, settings)):
                return url
    return None


# ---------------------------------------------------------------- storing


def store(session: Session, events: Iterable[Found]) -> int:
    """Add new events and correct the ones that changed. The latest announcement wins, in whatever order they come."""
    companies = {c.symbol: c.id for c in session.scalars(select(Company))}
    changed = 0
    for new in events:
        if new.symbol not in companies:
            continue
        old = _known(session.scalars(select(Event).where(Event.company_id == companies[new.symbol])).all(), new)
        if not old and new.kind:
            session.add(Event(company_id=companies[new.symbol], **{name: getattr(new, name) for name in COLUMNS[1:]}))
        elif old and _correct(old, new):
            old.changed_at = now()
        else:
            continue
        session.flush()
        changed += 1
    return changed


def _known(mine: Iterable[Event], new: Found) -> Event | None:
    """The stored event that this announcement is about."""
    def same(event: Event) -> bool:
        if event.kind != new.kind:
            return False
        if new.kind == RESULTS:  # a company publishes one set of results for a quarter
            return quarter_before(event.day) == quarter_before(new.day)
        # An interim and a special dividend can have the same record date.
        return event.day == new.day and _sort(event.detail) == _sort(new.detail)

    moved = [e for e in mine if new.moved_from and e.day == new.moved_from and e.kind != DIVIDEND]
    return next(iter(moved + [e for e in mine if same(e)]), None)


def _sort(detail: str) -> list[str]:
    """"Third interim dividend" is the "Interim dividend" of an earlier announcement."""
    return detail.lower().split()[-2:] if detail.endswith("ividend") else []


def _correct(old: Event, new: Found) -> bool:
    if new.announced_on < old.announced_on:
        return False
    values = {"day": new.day, "amount": new.amount, "detail": new.detail}
    if CALLED_OFF not in (new.detail, old.detail) and (new.moved_from or new.day == old.day):
        values |= {"amount": new.amount or old.amount, "detail": max(new.detail, old.detail, key=len)}
    if all(getattr(old, name) == value for name, value in values.items()):
        return False
    for name, value in (values | {"announced_on": new.announced_on, "source_url": new.source_url}).items():
        setattr(old, name, value)
    return True


def save(session: Session, folder: Path) -> int:
    rows = session.execute(select(Company.symbol, Event).join(Event, Event.company_id == Company.id).order_by(
        Event.day, Company.symbol, Event.kind)).all()
    with open(folder / "events.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        writer.writerows([symbol, *(getattr(event, name) for name in COLUMNS[1:])] for symbol, event in rows)
    with open(folder / "bulletins.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["day", "source_url"])
        writer.writerows([b.day, b.source_url] for b in session.scalars(select(Bulletin).order_by(Bulletin.day)))
    return len(rows)


def load(session: Session, folder: Path) -> int:
    """Add what is in the two files. Returns how many events were new or changed."""
    if not (folder / "events.csv").is_file():
        return 0
    with open(folder / "events.csv", encoding="utf-8", newline="") as handle:
        changed = store(session, [Found(**{**row, "day": date.fromisoformat(row["day"]),
                                           "announced_on": date.fromisoformat(row["announced_on"])})
                                  for row in csv.DictReader(handle)])
    known = set(session.scalars(select(Bulletin.day)))
    with open(folder / "bulletins.csv", encoding="utf-8", newline="") as handle:
        session.add_all(Bulletin(day=day, source_url=row["source_url"]) for row in csv.DictReader(handle)
                        if (day := date.fromisoformat(row["day"])) not in known)
    return changed


def coming(session: Session, today: date) -> list[tuple[Company, Event]]:
    return [tuple(row) for row in session.execute(select(Company, Event).join(
        Event, Event.company_id == Company.id).where(
            Event.day >= today, Event.detail != CALLED_OFF).order_by(Event.day, Company.name)).all()]


@dataclass
class Season:
    """The results that companies have still to publish."""

    quarter: date
    last_day: date
    undated: list[Company]  # neither published nor dated, as far as this app knows


def season(session: Session, today: date) -> Season:
    quarter = quarter_before(today)
    if last_day_for_results(quarter) < today:
        quarter = quarter_before(quarter + timedelta(days=95))
    dated = {e.company_id for e in session.scalars(select(Event).where(
        Event.kind == RESULTS, Event.day > quarter, Event.detail != CALLED_OFF))}
    published = set(session.scalars(select(Report.company_id).where(Report.period_end >= quarter)))
    companies = session.scalars(select(Company).where(Company.symbol != "BSE").order_by(Company.name))
    return Season(quarter, last_day_for_results(quarter), [c for c in companies if c.id not in dated | published])
