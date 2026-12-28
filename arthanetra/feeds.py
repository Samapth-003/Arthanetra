"""Finds new results filings in the feeds that BSE offers for automatic reading."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree

from sqlalchemy import select

from .config import Settings
from .db import BatchItem, Database, Report, now
from .errors import ArthanetraError, DuplicateReport
from .fetch import download, download_report
from .ingest import Importer, ImportRequest
from .market import scrip_codes

BSE_FEED = "https://www.bseindia.com/data/xml/announcements.xml"
_RESULTS = re.compile(r"(?i)financial results?|results? for (?:the )?(?:quarter|half|period|year)|outcome of (?:the )?"
                      r"(?:board|meeting)|board meeting outcome|(?:un-?)?audited")
_NOT_RESULTS = re.compile(r"(?i)newspaper|advertis|transcript|recording|presentation|investor meet|analyst"
                          r"|clarification")


@dataclass
class Filing:
    symbol: str
    url: str
    title: str
    published_on: date | None


def read_feed(data: bytes, codes: dict[str, str]) -> list[Filing]:
    """Filings of the listed companies that may hold results, oldest first."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:  # a feed never needs these, and they can be abused
        return []
    found = []
    for item in ElementTree.fromstring(data).iter("item"):
        text = {child.tag.lower(): (child.text or "").strip() for child in item}
        symbol = codes.get(text.get("scripcode", ""))
        title, url = text.get("description", ""), text.get("link", "")
        if not symbol or not url.lower().endswith(".pdf") or not _RESULTS.search(title) or _NOT_RESULTS.search(title):
            continue
        try:
            day = datetime.strptime(text.get("pubdate", "")[:11], "%d-%b-%Y").date()
        except ValueError:
            day = None
        found.append(Filing(symbol, url, title, day))
    return found[::-1]


def new_filings(settings: Settings, fetch=download) -> list[Filing]:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "feed.xml"
        fetch(BSE_FEED, path, settings, starts_with=b"<?xml", kind="feed")
        return read_feed(path.read_bytes(), scrip_codes(settings.seed_dir))


def remember(database: Database, urls: list[str]) -> None:
    """Filings that an earlier run looked at. They are not downloaded again."""
    with database.session() as session:
        session.add_all(BatchItem(source_url=url, symbol="", status="failed", detail="No results table",
                                  updated_at=now()) for url in urls)


def import_filings(importer: Importer, database: Database, filings: list[Filing],
                   fetch=download_report) -> Iterator[tuple[Filing, str]]:
    """Read each filing once. Those without a results table are remembered and left out next time.

    A filing that could not be downloaded is not remembered, so the next round tries it again.
    """
    for filing in filings:
        name = filing.url.rsplit("/", 1)[-1]  # BSE moves older filings to another folder, with the same name
        with database.session() as session:
            if session.scalar(select(BatchItem.id).where(BatchItem.source_url == filing.url)) \
                    or session.scalar(select(Report.id).where(Report.source_url.endswith("/" + name, autoescape=True))):
                continue
        report_id = None
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "filing.pdf"
            try:
                fetch(filing.url, target, importer.settings)
            except ArthanetraError:
                yield filing, "not downloaded"
                continue
            try:
                report_id = importer.run(target, ImportRequest(
                    filing.symbol, "quarterly_results", published_on=filing.published_on, source_url=filing.url))
                status, detail = "imported", "New results"
            except DuplicateReport as error:
                status, detail = "duplicate", str(error)
            except ArthanetraError as error:
                status, detail = "failed", str(error)
        with database.session() as session:
            session.add(BatchItem(source_url=filing.url, symbol=filing.symbol, status=status, detail=detail,
                                  report_id=report_id, updated_at=now()))
        yield filing, status
