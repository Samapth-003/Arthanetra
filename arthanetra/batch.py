"""Batch import from the curated manifest. Safe to stop and run again."""

from __future__ import annotations

import csv
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import select

from .db import BatchItem, Database, Report, now
from .errors import ArthanetraError, DuplicateReport
from .fetch import download_report
from .ingest import Importer, ImportRequest

IN_LIBRARY = {"imported", "needs_review"}
FINISHED = IN_LIBRARY | {"quarantined", "duplicate", "removed"}


@dataclass
class ManifestRow:
    symbol: str
    filing_type: str
    period_end: date
    url: str
    published_on: date | None
    corrected_edition: bool
    automatic: bool
    note: str


def read_manifest(path: Path) -> list[ManifestRow]:
    with open(path, encoding="utf-8", newline="") as handle:
        return [ManifestRow(
            r["symbol"], r["filing_type"], date.fromisoformat(r["period_end"]), r["url"],
            date.fromisoformat(r["published_on"]) if r["published_on"] else None,
            r["corrected_edition"] == "yes", r["automatic_download"] == "yes", r["note"],
        ) for r in csv.DictReader(handle)]


def run_batch(importer: Importer, database: Database, rows: list[ManifestRow],
              symbols: set[str] | None = None, retry: bool = False,
              fetch=download_report) -> Iterator[BatchItem]:
    """Import each row and record its result before moving to the next."""
    for row in rows:
        if symbols and row.symbol not in symbols:
            continue
        with database.session() as session:
            known = session.scalar(select(BatchItem).where(BatchItem.source_url == row.url))
        if known and known.status in FINISHED and not (retry and known.status not in IN_LIBRARY):
            yield known
            continue
        status, detail, report_id = _import_one(importer, database, row, fetch)
        with database.session() as session:
            item = session.scalar(select(BatchItem).where(BatchItem.source_url == row.url))
            if item is None:
                item = BatchItem(source_url=row.url, symbol=row.symbol, status=status)
                session.add(item)
            item.status, item.detail, item.report_id, item.updated_at = status, detail, report_id, now()
        yield item


def _import_one(importer, database, row, fetch) -> tuple[str, str, int | None]:
    if not row.automatic:
        return "failed", f"This site refuses automatic downloads. {row.note}", None
    with database.session() as session:
        stored = session.scalar(select(Report.id).where(
            Report.source_url == row.url, Report.status.in_(("ready", "needs_review"))).limit(1))
    if stored:
        return "duplicate", "Its figures are in the library already.", stored
    try:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "report.pdf"
            fetch(row.url, target, importer.settings)
            report_id = importer.run(target, ImportRequest(
                symbol=row.symbol, filing_type=row.filing_type, period_end=row.period_end,
                published_on=row.published_on, source_url=row.url,
                corrected_edition=row.corrected_edition))
    except DuplicateReport as error:
        return "duplicate", str(error), None
    except ArthanetraError as error:
        return "failed", str(error), None
    with database.session() as session:
        report = session.get(Report, report_id)
        status = "imported" if report.status == "ready" else report.status
        return status, report.status_note, report_id
