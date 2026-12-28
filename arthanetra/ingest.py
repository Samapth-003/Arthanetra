"""The import pipeline: check, read, extract, verify, store.

Every route (web upload, command line, batch download) ends up here, so every
company is treated by the same rules.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .catalogue import get_company
from .config import Settings
from .db import AnswerCache, AuditEntry, BatchItem, Company, Database, Embedding, Fact, FactHistory, Passage, Report
from .errors import DuplicateReport, InvalidDocument, NotAvailable, NotFound
from .extraction import ocr
from .extraction.model import EMBEDDED_OCR, PageText, group_lines
from .extraction.reader import assign_printed_pages, check_signature, count_pages, read_pdf
from .extraction.results import belongs_to_another, looks_like_results, read_results, stated_quarter
from .extraction.statements import FactCandidate, extract_facts, fiscal_year_of, match_title
from .extraction.verify import check_issuer, is_synthetic, reporting_standard
from .numbers import to_crore
from .plausible import doubt_changed_rows, hold_back
from .retrieval.chunk import chunk_pages

FILING_TYPES = {"annual_report": "Annual report", "quarterly_results": "Quarterly results",
                "annual_results": "Annual results"}
SHORTEST_ANNUAL_REPORT = 100  # pages. Notices and results are shorter, and no report read so far has under 140.


@dataclass
class ImportRequest:
    symbol: str
    filing_type: str = "annual_report"
    fiscal_year: int | None = None  # 2025 means FY2024-25
    period_end: date | None = None
    published_on: date | None = None
    source_url: str | None = None
    file_name: str | None = None
    corrected_edition: bool = False
    automatic: bool = False  # nobody checks it, so a document with a problem is refused instead of set aside


def checksum_of(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def pdf_path(settings: Settings, report: Report) -> Path:
    return settings.pdf_dir / f"{report.checksum}.pdf"


class Importer:
    def __init__(self, settings: Settings, database: Database, embedder=None,
                 ocr_factory: Callable[[], ocr.OcrEngine] | None = None):
        self.settings, self.database, self.embedder = settings, database, embedder
        self._ocr_factory = ocr_factory or (lambda: ocr.RapidEngine(settings))
        self._ocr_available = ocr_factory is not None or ocr.ocr_installed()
        self._engine: ocr.OcrEngine | None = None

    # ------------------------------------------------------------ import

    def run(self, path: Path, request: ImportRequest) -> int:
        """Import one PDF and return the report ID."""
        if request.filing_type not in FILING_TYPES:
            raise InvalidDocument(f"Unknown filing type: {request.filing_type[:30]!r}")
        check_signature(path, self.settings)
        digest = checksum_of(path)
        with self.database.session() as session:
            company = get_company(session, request.symbol)
            existing = session.scalar(select(Report).where(Report.checksum == digest))
            if existing:
                raise DuplicateReport(f"This exact file was already imported as report {existing.id}.")
            symbol, profile, company_id = company.symbol, company.profile, company.id
            catalogue = [(c.symbol, c.name) for c in session.scalars(select(Company))]

        quarterly = request.filing_type == "quarterly_results"
        if request.automatic and not quarterly and count_pages(path, self.settings) < SHORTEST_ANNUAL_REPORT:
            raise InvalidDocument("This document is too short for an annual report.")
        pages = read_pdf(path, self.settings)
        pages, ocr_count, unread = self._read_scans(path, pages, quarterly)
        if quarterly:
            quarter = request.period_end or stated_quarter(pages)
            if quarter is None:
                raise InvalidDocument("This document does not say which quarter it covers.")
            known = self._yearly_figures(company_id, quarter)
            facts = read_results(pages, profile, quarter, known)
            if not facts:
                raise InvalidDocument("No table of quarterly results was found in this document.")
            if belongs_to_another(facts, known):
                raise InvalidDocument("The yearly figures do not fit the annual report of this company, so this is "
                                      "probably the filing of another one.")
        else:
            facts = extract_facts(pages, profile, annual=True)
            if request.automatic:
                self._check_new_annual(company_id, facts)
        issuer = check_issuer(pages, symbol, catalogue)
        chunks = chunk_pages(pages)

        problems = [] if issuer.confirmed else [issuer.note]
        period_end, period_problem = _document_period(facts, request)
        if period_problem:
            problems.append(period_problem)

        settings = self.settings
        settings.ensure_dirs()
        stored = settings.pdf_dir / f"{digest}.pdf"
        shutil.copyfile(path, stored)
        try:
            with self.database.session() as session:
                older = self._same_period(session, company_id, request.filing_type, period_end)
                if older and not request.corrected_edition:
                    problems.append(
                        f"Report {older.id} already covers this period. If this is a corrected "
                        "edition, release it as one. Otherwise delete it.")
                if problems and request.automatic:
                    raise InvalidDocument(" ".join(problems))
                fiscal_year = fiscal_year_of(period_end, 12 if period_end and period_end.month == 3 else 3)
                report = Report(
                    company_id=company_id, title="", filing_type=request.filing_type,
                    fiscal_year=fiscal_year, period_end=period_end,
                    published_on=request.published_on, source_url=request.source_url,
                    source_file=request.file_name, checksum=digest, page_count=len(pages),
                    reporting_standard=reporting_standard(pages), status="ready",
                    is_synthetic=is_synthetic(pages), ocr_pages=ocr_count, unread_pages=unread)
                report.title = report_title(symbol, report)
                session.add(report)
                session.flush()
                for candidate in facts:
                    session.add(_to_fact(candidate, company_id, report))
                session.add_all(_to_passage(c, company_id, report.id) for c in chunks)
                session.flush()
                if problems:
                    report.status, report.status_note = "quarantined", " ".join(problems)
                else:
                    if older:
                        report.supersedes_id, older.superseded = older.id, True
                    refresh_status(session, report)
                    for changed in hold_back(session, company_id):
                        refresh_status(session, changed)
                refresh_restatements(session, company_id)
                clear_answers(session, company_id)
                audit(session, "import", f"Report {report.id} ({symbol}): {report.status}")
                report_id = report.id
        except Exception:
            stored.unlink(missing_ok=True)
            raise
        self.embed_report(report_id)
        return report_id

    def add_text(self, report_id: int, path: Path) -> int:
        """Store the words of a report whose figures are already known. Returns the number of passages."""
        chunks = chunk_pages(read_pdf(path, self.settings))
        with self.database.session() as session:
            report = get_report(session, report_id)
            session.execute(delete(Passage).where(Passage.report_id == report_id))
            session.add_all(_to_passage(c, report.company_id, report_id) for c in chunks)
        self.embed_report(report_id)
        return len(chunks)

    def _check_new_annual(self, company_id: int, facts: list[FactCandidate]) -> None:
        """Refuse a long document that is not the next annual report of this company."""
        year = max((f.period_end for f in facts if f.period_end), default=None)
        if year is None or len({f.metric_key for f in facts}) < 3:
            raise InvalidDocument("No annual report with financial statements was found in this document.")
        with self.database.session() as session:
            newest = session.scalar(select(func.max(Report.period_end)).where(
                Report.company_id == company_id, Report.filing_type == "annual_report",
                Report.status.in_(("ready", "needs_review"))))
            if newest and newest >= year:
                raise InvalidDocument(f"The annual report for the year to {newest:%d %b %Y} is already stored.")
            if doubt_changed_rows(session, company_id, facts):
                raise InvalidDocument("The figures do not fit the earlier filings of this company, so this is "
                                      "probably the report of another one.")

    def _yearly_figures(self, company_id: int, quarter: date) -> dict[str, dict[str, Decimal]]:
        """Figures of the last full year from the annual report, used to check the results table."""
        year_end = date(quarter.year, 3, 31)  # the filing for March prints the year that ends with it
        known: dict[str, dict[str, Decimal]] = {}
        with self.database.session() as session:
            for fact in session.scalars(select(Fact).join(Report).where(
                    Fact.company_id == company_id, Fact.months == 12, Fact.period_end == year_end,
                    Report.filing_type == "annual_report", Report.superseded.is_(False),
                    Fact.review_status.in_(("validated", "corrected")))):
                if fact.unit == "crore" and fact.value:
                    known.setdefault(fact.scope, {}).setdefault(fact.metric_key, fact.value)
        return known

    def _read_scans(self, path: Path, pages: list[PageText], quarterly: bool = False
                    ) -> tuple[list[PageText], int, int]:
        """OCR pages with no usable text, then scans of financial statements."""
        blank = [p.index for p in pages if p.needs_ocr]
        scanned = [p.index for p in pages if p.method == EMBEDDED_OCR
                   and (looks_like_results(p) if quarterly
                        else any(match_title(line) for line in group_lines(p.words)[:16]))]
        wanted = (blank + scanned)[: self.settings.ocr_max_pages]
        if not wanted:
            return pages, 0, 0
        try:
            if not (self.settings.ocr_enabled and self._ocr_available):
                raise NotAvailable("This filing is a scan, and the part of the app that reads scans is not installed.")
            self._engine = self._engine or self._ocr_factory()
        except NotAvailable:
            if quarterly and scanned:  # the text layer inside such a scan mixes up the columns
                raise
            return pages, 0, len(blank)
        by_index = {p.index: p for p in pages}
        for index in wanted:
            by_index[index] = ocr.ocr_page(path, by_index[index], self._engine, self.settings)
        result = [by_index[p.index] for p in pages]
        assign_printed_pages(result)
        return result, len(wanted), len(set(blank) - set(wanted))

    def _same_period(self, session, company_id, filing_type, period_end) -> Report | None:
        if period_end is None:
            return None
        return session.scalar(select(Report).where(
            Report.company_id == company_id, Report.filing_type == filing_type,
            Report.period_end == period_end, Report.superseded.is_(False),
            Report.status.in_(("ready", "needs_review"))).order_by(Report.id.desc()))

    def embed_report(self, report_id: int) -> int:
        """Create vectors for passages that have none. Does nothing without the model."""
        from .retrieval.embed import semantic_installed

        if not (self.embedder and self.settings.semantic_enabled and semantic_installed()):
            return 0
        with self.database.session() as session:
            done = select(Embedding.passage_id).where(Embedding.model == self.embedder.name)
            passages = list(session.scalars(select(Passage).where(
                Passage.report_id == report_id, Passage.id.not_in(done))))
            if not passages:
                return 0
            try:
                vectors = self.embedder.encode([f"{p.heading}\n{p.text}" for p in passages])
            except NotAvailable:
                return 0
            for passage, vector in zip(passages, vectors, strict=True):
                session.add(Embedding(passage_id=passage.id, model=self.embedder.name,
                                      vector=vector.tobytes()))
            return len(passages)

    # ------------------------------------------------------------ management

    def delete(self, report_id: int) -> None:
        """Remove a report with its facts, passages, vectors, answers and PDF."""
        with self.database.session() as session:
            report = get_report(session, report_id)
            path, company_id = pdf_path(self.settings, report), report.company_id
            if report.supersedes_id:
                older = session.get(Report, report.supersedes_id)
                if older:
                    older.superseded = False
            for item in session.scalars(select(BatchItem).where(BatchItem.report_id == report_id)):
                item.status, item.detail, item.report_id = "removed", "Deleted by an administrator.", None
            session.execute(delete(Report).where(Report.id == report_id))
            session.expire_all()
            clear_answers(session, company_id)
            refresh_restatements(session, company_id)
            audit(session, "delete", f"Report {report_id} removed with its facts, passages, vectors and answers")
        path.unlink(missing_ok=True)

    def release(self, report_id: int, reason: str, corrected_edition: bool = False) -> None:
        """Let an administrator accept a quarantined report."""
        with self.database.session() as session:
            report = get_report(session, report_id)
            if report.status != "quarantined":
                raise InvalidDocument("Only a quarantined report can be released.")
            if not reason.strip():
                raise InvalidDocument("Give a reason for releasing this report.")
            older = self._same_period(session, report.company_id, report.filing_type, report.period_end)
            if older and not corrected_edition:
                raise InvalidDocument(
                    f"Report {older.id} covers the same period. Release this as a corrected edition.")
            if older:
                report.supersedes_id, older.superseded = older.id, True
            report.status_note = f"Released: {reason.strip()}"
            refresh_status(session, report)
            refresh_restatements(session, report.company_id)
            clear_answers(session, report.company_id)
            audit(session, "release", f"Report {report_id}: {reason.strip()}")


# ---------------------------------------------------------------- helpers


def _document_period(facts: list[FactCandidate], request: ImportRequest) -> tuple[date | None, str | None]:
    ends = [f.period_end for f in facts if f.period_end]
    found = max(ends, default=None)
    if found is None:
        stated = request.period_end or (date(request.fiscal_year, 3, 31) if request.fiscal_year else None)
        return stated, None
    if request.period_end and request.period_end != found:
        return found, (f"The document's latest period ends on {found:%d %b %Y}, "
                       f"not {request.period_end:%d %b %Y}.")
    actual = fiscal_year_of(found, 12 if found.month == 3 else 3)
    if request.fiscal_year and actual != request.fiscal_year:
        return found, f"The document covers {fy_label(actual)}, not {fy_label(request.fiscal_year)}."
    return found, None


def fy_label(year: int | None) -> str:
    return f"FY{year - 1}–{year % 100:02d}" if year else "Unknown year"


def report_title(symbol: str, report: Report) -> str:
    kind = FILING_TYPES[report.filing_type]
    if report.filing_type == "quarterly_results" and report.period_end:
        return f"{symbol} {kind}, period ended {report.period_end:%d %b %Y}"
    return f"{symbol} {kind} {fy_label(report.fiscal_year)}"


def _to_fact(c: FactCandidate, company_id: int, report: Report) -> Fact:
    return Fact(
        company_id=company_id, report_id=report.id, metric_key=c.metric_key, row_label=c.row_label,
        heading=c.heading, statement=c.statement, scope=c.scope, scope_basis=c.scope_basis,
        period_end=c.period_end, months=c.months, fiscal_year=c.fiscal_year, currency=c.currency,
        original_unit=c.original_unit, raw_text=c.raw_text, raw_value=c.raw_value, value=c.value,
        unit=c.unit, page_index=c.page_index, printed_page=c.printed_page,
        x0=c.bbox[0], y0=c.bbox[1], x1=c.bbox[2], y1=c.bbox[3], label_x0=c.label_x0,
        method=c.method, confidence=c.confidence,
        is_comparative=bool(report.period_end and c.period_end and c.period_end < report.period_end),
        review_status="needs_review" if c.problems else "validated",
        review_note=" ".join(dict.fromkeys(c.problems)))


def _to_passage(chunk, company_id: int, report_id: int) -> Passage:
    x0, y0, x1, y1 = chunk.bbox
    return Passage(company_id=company_id, report_id=report_id, page_index=chunk.page_index,
                   printed_page=chunk.printed_page, heading=chunk.heading, text=chunk.text, scope=chunk.scope,
                   method=chunk.method, suspicious=chunk.suspicious, x0=x0, y0=y0, x1=x1, y1=y1)


def get_report(session: Session, report_id: int) -> Report:
    report = session.get(Report, report_id)
    if report is None:
        raise NotFound("That report does not exist.")
    return report


def refresh_status(session: Session, report: Report) -> None:
    session.flush()
    states = [s for s in session.scalars(select(Fact.review_status).where(Fact.report_id == report.id))]
    notes = [report.status_note] if report.status_note.startswith("Released:") else []
    waiting = states.count("needs_review")
    if not states:
        notes.append("No financial statement could be read. Search still works on the text.")
    if waiting:
        notes.append("1 figure waits for review." if waiting == 1 else f"{waiting} figures wait for review.")
    if report.unread_pages:
        pages = "1 page is" if report.unread_pages == 1 else f"{report.unread_pages} pages are"
        notes.append(f"{pages} not readable as text.")
    report.status = "needs_review" if waiting or not states else "ready"
    report.status_note = " ".join(notes)


def refresh_restatements(session: Session, company_id: int) -> None:
    """Mark a comparative figure that differs from the one first reported."""
    session.flush()
    rows = session.scalars(
        select(Fact).join(Report).where(
            Fact.company_id == company_id, Report.superseded.is_(False),
            Report.status.in_(("ready", "needs_review")), Fact.review_status != "rejected",
            Fact.period_end.is_not(None))).all()
    groups: dict[tuple, list[Fact]] = {}
    for fact in rows:
        groups.setdefault((fact.metric_key, fact.scope, fact.period_end, fact.months), []).append(fact)
    for group in groups.values():
        first = next((f for f in group if not f.is_comparative and f.value is not None), None)
        for fact in group:
            fact.restated = bool(
                first and fact is not first and fact.is_comparative and fact.value is not None
                and abs(fact.value - first.value) > rounding_allowance(fact, first))


def rounding_allowance(*facts: Fact):
    """Two prints of one figure may differ by their rounding, and no more."""
    total = Decimal(0)
    for fact in facts:
        decimals = max(0, -fact.raw_value.as_tuple().exponent) if fact.raw_value is not None else 0
        digit = Decimal(1).scaleb(-decimals)
        if fact.unit == "crore" and fact.original_unit not in ("unknown", "crore"):
            digit = to_crore(digit, fact.original_unit)
        total += digit / 2
    return total


def clear_answers(session: Session, company_id: int) -> None:
    session.execute(delete(AnswerCache).where(AnswerCache.company_id == company_id))


def audit(session: Session, action: str, detail: str) -> None:
    session.add(AuditEntry(action=action, detail=detail))


def add_history(session: Session, fact: Fact, action: str, old, new, reason: str) -> None:
    session.add(FactHistory(fact_id=fact.id, action=action, old_value=old, new_value=new, reason=reason))
