"""Finds new results and annual reports in the feeds that BSE offers for automatic reading."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .db import BatchItem, Company, Database, Report, now
from .errors import ArthanetraError, DuplicateReport, TooLarge
from .fetch import download, download_report
from .ingest import FILING_TYPES, Importer, ImportRequest
from .market import scrip_codes

BSE_FEED = "https://www.bseindia.com/data/xml/announcements.xml"
_RESULTS = re.compile(r"(?i)financial results?|results? for (?:the )?(?:quarter|half|period|year)|outcome of (?:the )?"
                      r"(?:board|meeting)|board meeting outcome|(?:un-?)?audited")
_NOT_RESULTS = re.compile(r"(?i)newspaper|advertis|transcript|recording|presentation|investor meet|analyst"
                          r"|clarification")
# Companies word this freely. A notice that slips through is refused later, because it holds no statements.
_ANNUAL = re.compile(r"(?i)annual report\b|integrated report\b|\breg(?:ulation)?s?\.? *34\b"
                     r"|notice\b.*(?:annual general meeting|\bagm\b)")
_NOT_ANNUAL = re.compile(r"(?i)financial results?|corrigend|addend|letter to|web-?link|proceedings|voting results?")
# Some companies write only "General update". From May to September that may be the annual report too.
_VAGUE = re.compile(r"(?i)^\W*$|attached|enclos|annexure|general update")
_SEASON = range(5, 10)


@dataclass
class Filing:
    symbol: str
    url: str
    title: str
    published_on: date | None
    filing_type: str = "quarterly_results"
    certain: bool = True  # False: the words of the announcement do not say what it is


def filing_type_of(title: str) -> str | None:
    """What an announcement may hold, judging by the words of the company. None: nothing to read."""
    if _NOT_RESULTS.search(title):
        return None
    if _ANNUAL.search(title) and not _NOT_ANNUAL.search(title):
        return "annual_report"
    return "quarterly_results" if _RESULTS.search(title) else None


def read_feed(data: bytes, codes: dict[str, str]) -> list[Filing]:
    """Filings of the listed companies that may hold results or an annual report, oldest first."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:  # a feed never needs these, and they can be abused
        return []
    found = []
    for item in ElementTree.fromstring(data).iter("item"):
        text = {child.tag.lower(): (child.text or "").strip() for child in item}
        symbol = codes.get(text.get("scripcode", ""))
        title, url = text.get("description", ""), text.get("link", "")
        if not symbol or not url.lower().endswith(".pdf"):
            continue
        try:
            day = datetime.strptime(text.get("pubdate", "")[:11], "%d-%b-%Y").date()
        except ValueError:
            day = None
        if kind := filing_type_of(title):
            found.append(Filing(symbol, url, title, day, kind))
        elif day and day.month in _SEASON and _VAGUE.search(title) and not _NOT_RESULTS.search(title):
            found.append(Filing(symbol, url, title, day, "annual_report", certain=False))
    return found[::-1]


def new_filings(settings: Settings, fetch=download) -> list[Filing]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "feed.xml"
        fetch(BSE_FEED, path, settings, starts_with=b"<?xml", kind="feed")
        return read_feed(path.read_bytes(), scrip_codes(settings.seed_dir))


def remember(database: Database, urls: list[str]) -> None:
    """Filings that an earlier run looked at. They are not downloaded again."""
    with database.session() as session:
        session.add_all(BatchItem(source_url=url, symbol="", status="failed", detail="Looked at before",
                                  updated_at=now()) for url in urls)


def import_filings(importer: Importer, database: Database, filings: list[Filing],
                   fetch=download_report) -> Iterator[tuple[Filing, str]]:
    """Read each filing once. Those without the expected figures are remembered and left out next time.

    A filing that could not be downloaded is not remembered, so the next round tries it again.
    """
    for filing in filings:
        name = filing.url.rsplit("/", 1)[-1]  # BSE moves older filings to another folder, with the same name
        with database.session() as session:
            if session.scalar(select(BatchItem.id).where(BatchItem.source_url == filing.url)) \
                    or session.scalar(select(Report.id).where(Report.source_url.endswith("/" + name, autoescape=True))):
                continue
            if not filing.certain and _has_annual_report(session, filing):
                continue
        status, detail, report_id = _read(importer, filing, fetch)
        if status != "not downloaded":
            with database.session() as session:
                session.add(BatchItem(source_url=filing.url, symbol=filing.symbol, status=status, detail=detail,
                                      report_id=report_id, updated_at=now()))
        yield filing, status


def _has_annual_report(session: Session, filing: Filing) -> bool:
    """True when the report for the last financial year is stored, so an unclear filing need not be fetched."""
    return session.scalar(select(Report.id).join(Company).where(
        Company.symbol == filing.symbol, Report.filing_type == "annual_report",
        Report.period_end >= date(filing.published_on.year, 3, 31)).limit(1)) is not None


def _read(importer: Importer, filing: Filing, fetch) -> tuple[str, str, int | None]:
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "filing.pdf"
        try:
            fetch(filing.url, target, importer.settings)
        except TooLarge as error:
            return "failed", str(error), None
        except ArthanetraError as error:
            return "not downloaded", str(error), None
        try:
            report_id = importer.run(target, ImportRequest(
                filing.symbol, filing.filing_type, published_on=filing.published_on, source_url=filing.url,
                automatic=True))
        except DuplicateReport as error:
            return "duplicate", str(error), None
        except ArthanetraError as error:
            return "failed", str(error), None
    return "imported", FILING_TYPES[filing.filing_type], report_id
