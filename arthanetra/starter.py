"""The figures that come with the app, so that every company works on the first start.

`data/starter/` holds what the app read from the official filings: each figure with
the address of its filing and the page. The PDFs are not included. When a page is
needed, the app downloads that filing from its source.
"""

from __future__ import annotations

import csv
import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from . import events
from .config import Settings
from .db import TRUSTED, Company, Database, Fact, Report, ToneSummary
from .extraction.statements import fiscal_year_of
from .fetch import download
from .ingest import refresh_restatements, report_title
from .numbers import UNITS_PER_CRORE, to_crore

REPORT_COLUMNS = ["key", "symbol", "filing_type", "period_end", "published_on", "reporting_standard", "source_url",
                  "checksum", "page_count"]
FIGURE_COLUMNS = ["report", "metric", "scope", "period_end", "months", "printed", "unit", "page", "row_label",
                  "x0", "y0", "x1", "y1", "label_x0", "method"]


def save(database: Database, folder: Path) -> tuple[int, int]:
    """Write the checked figures of the library to `folder`. Returns (reports, figures)."""
    folder.mkdir(parents=True, exist_ok=True)
    with database.session() as session:
        reports = list(session.scalars(
            select(Report).join(Company).where(
                Report.is_synthetic.is_(False), Report.superseded.is_(False), Report.source_url.is_not(None),
                Report.status.in_(("ready", "needs_review")))
            .order_by(Company.symbol, Report.period_end, Report.filing_type)))
        with open(folder / "reports.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(REPORT_COLUMNS)
            for r in reports:
                writer.writerow([_key(r.checksum), r.company.symbol, r.filing_type, r.period_end, r.published_on or "",
                                 r.reporting_standard, r.source_url, r.checksum, r.page_count])
        count = 0
        with open(folder / "figures.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(FIGURE_COLUMNS)
            for r in reports:
                for f in session.scalars(select(Fact).where(
                        Fact.report_id == r.id, Fact.review_status.in_(TRUSTED), Fact.raw_value.is_not(None),
                        Fact.period_end.is_not(None), Fact.months >= 0).order_by(
                        Fact.scope, Fact.months, Fact.period_end, Fact.metric_key)):
                    writer.writerow([_key(r.checksum), f.metric_key, f.scope, f.period_end, f.months,
                                     format(f.raw_value, "f"), f.original_unit, f.page_index,
                                     " ".join(f.row_label.split())[:80].strip(),
                                     *(round(v, 1) for v in (f.x0, f.y0, f.x1, f.y1, f.label_x0)), f.method])
                    count += 1
        tones = {r.checksum: {"model": t.model, "counts": json.loads(t.counts), "examples": json.loads(t.examples)}
                 for r in reports for t in session.scalars(select(ToneSummary).where(ToneSummary.report_id == r.id))}
        (folder / "tone.json").write_text(json.dumps(tones, ensure_ascii=False, indent=1), "utf-8")
        events.save(session, folder)
    return len(reports), count


def _key(checksum: str) -> str:
    """Ties the figures to their report. It never changes, unlike a row number."""
    return checksum[:12]


def _rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _missing(session: Session, rows: list[dict[str, str]], companies: dict[str, Company]) -> list[dict[str, str]]:
    stored = set(session.scalars(select(Report.checksum)))
    periods = {(r.company_id, r.filing_type, r.period_end) for r in session.scalars(select(Report))}
    return [r for r in rows if r["checksum"] not in stored and r["symbol"] in companies and (
        companies[r["symbol"]].id, r["filing_type"], date.fromisoformat(r["period_end"])) not in periods]


def update(database: Database, settings: Settings, fetch=download) -> int:
    """Get what was collected on GitHub since this copy was made. Returns how many filings were added."""
    if not settings.starter_url:
        return 0
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        for file, begin in (("events.csv", b"symbol,"), ("bulletins.csv", b"day,")):
            fetch(f"{settings.starter_url}/{file}", folder / file, settings, starts_with=begin, kind="list of events",
                  pause=0)
        with database.session() as session:
            events.load(session, folder)
        for file, begin in (("reports.csv", b"key,"), ("figures.csv", b"report,"), ("tone.json", b"{")):
            fetch(f"{settings.starter_url}/{file}", folder / file, settings, starts_with=begin, kind="list of figures",
                  pause=0)
            if file == "reports.csv":
                with database.session() as session:
                    companies = {c.symbol: c for c in session.scalars(select(Company))}
                    if not _missing(session, _rows(folder / file), companies):
                        return 0
        return load(database, folder)


def load(database: Database, folder: Path) -> int:
    """Add the reports and events that are not in the library yet. Returns how many reports."""
    with database.session() as session:
        events.load(session, folder)
    if not (folder / "reports.csv").is_file():
        return 0
    with database.session() as session:
        companies = {c.symbol: c for c in session.scalars(select(Company))}
        new = _missing(session, _rows(folder / "reports.csv"), companies)
        if not new:
            return 0
        figures = _rows(folder / "figures.csv")
        ready = {row["report"] for row in figures}  # the two files may have been fetched a moment apart
        new = [r for r in new if r["key"] in ready]
        tones = json.loads((folder / "tone.json").read_text("utf-8"))
        added: dict[str, Report] = {}
        for row in new:
            end = date.fromisoformat(row["period_end"])
            report = Report(
                company_id=companies[row["symbol"]].id, title="", filing_type=row["filing_type"], period_end=end,
                fiscal_year=fiscal_year_of(end, 12 if end.month == 3 else 3), source_url=row["source_url"],
                published_on=date.fromisoformat(row["published_on"]) if row["published_on"] else None,
                reporting_standard=row["reporting_standard"], checksum=row["checksum"],
                page_count=int(row["page_count"]), status="ready")
            report.title = report_title(row["symbol"], report)
            session.add(report)
            session.flush()
            added[row["key"]] = report
            if tone := tones.get(report.checksum):
                session.add(ToneSummary(report_id=report.id, model=tone["model"], counts=json.dumps(tone["counts"]),
                                        examples=json.dumps(tone["examples"], ensure_ascii=False)))
        facts = [_fact(row, added[row["report"]]) for row in figures if row["report"] in added]
        for start in range(0, len(facts), 2000):
            session.execute(insert(Fact), facts[start:start + 2000])
        for company_id in {r.company_id for r in added.values()}:
            refresh_restatements(session, company_id)
        return len(new)


def _fact(row: dict[str, str], report: Report) -> dict:
    end, months, printed = date.fromisoformat(row["period_end"]), int(row["months"]), Decimal(row["printed"])
    money = row["unit"] in UNITS_PER_CRORE
    return {"company_id": report.company_id, "report_id": report.id, "metric_key": row["metric"],
            "row_label": row["row_label"], "heading": "", "statement": "", "scope": row["scope"],
            "scope_basis": "stated", "period_end": end, "months": months, "fiscal_year": fiscal_year_of(end, months),
            "currency": "INR", "original_unit": row["unit"], "raw_text": row["printed"], "raw_value": printed,
            "value": to_crore(printed, row["unit"]) if money else printed, "unit": "crore" if money else row["unit"],
            "page_index": int(row["page"]), "printed_page": None, "x0": float(row["x0"]), "y0": float(row["y0"]),
            "x1": float(row["x1"]), "y1": float(row["y1"]), "label_x0": float(row["label_x0"]),
            "method": row["method"], "confidence": 1.0, "restated": False, "review_note": "",
            "is_comparative": bool(report.period_end and end < report.period_end), "review_status": "validated"}
