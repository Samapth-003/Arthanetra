"""One set of functions used by the web API, the interface and the command line."""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from . import events, starter
from .batch import read_manifest, run_batch
from .calculations import Calculation, growth, ratio
from .catalogue import get_company, search_companies, seed_companies
from .config import Settings, get_settings
from .db import (
    BatchItem,
    Company,
    Database,
    Event,
    Fact,
    FactHistory,
    Headline,
    MarketDay,
    Passage,
    Report,
    india_now,
)
from .errors import ArthanetraError, BlockedSource, InvalidDocument, NotFound
from .feeds import fetch_feed, import_filings, read_feed, remember
from .fetch import download, download_report
from .ingest import (
    FILING_TYPES,
    Importer,
    ImportRequest,
    add_history,
    audit,
    checksum_of,
    clear_answers,
    fy_label,
    get_report,
    pdf_path,
    refresh_restatements,
    refresh_status,
)
from .llm import make_model
from .market import (
    StockAnalysis,
    analyse,
    confirmed_changes,
    missing_days,
    scrip_codes,
    stored_prices,
    update_prices,
)
from .metrics import BY_KEY, metric_label, metrics_for
from .numbers import UNITS_PER_CRORE, format_value, to_crore
from .picture import PROFIT, SALES, History, Summary, summary
from .preview import highlighted_png
from .qa import Answer, Filters, answer
from .records import (
    Point,
    all_trusted_facts,
    calculate,
    calculated_for,
    metric_months,
    period_label,
    series,
    trusted_facts,
)
from .retrieval.embed import Embedder
from .sentiment import LABELS, ReportTone, fetch_headlines, make_classifier, search_name, tone_of_report

PROFILE_WORDS = {"industrial": "a non-financial company", "bank": "a bank", "nbfc": "a non-bank lender",
                 "insurer": "an insurer"}


@dataclass
class Coverage:
    symbol: str
    name: str
    profile: str
    annual_years: list[int]
    missing_years: list[int]
    quarterly_reports: int
    waiting: int  # quarantined reports and reports with figures to review
    status: str


@dataclass
class ComparisonCell:
    symbol: str
    value: Decimal | None
    shown: str
    reason: str | None = None
    fact: Fact | None = None
    calculation: Calculation | None = None


@dataclass
class ComparisonRow:
    metric_key: str
    label: str
    cells: list[ComparisonCell]


@dataclass
class CompanyView:
    company: Company
    scope: str
    months: int
    rows: dict[str, list[Point]]  # metric key -> points
    periods: list[date]
    calculated: dict[str, dict[date, Calculation]] = field(default_factory=dict)


@dataclass
class NewsTone:
    model: str
    counts: dict[str, int]
    items: list[tuple[Headline, str]]  # newest first, with a label


class Arthanetra:
    def __init__(self, settings: Settings | None = None, embedder=None, ocr_factory=None, model=None,
                 classifier=None):
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.database = Database(self.settings.db_path)
        self.database.create()
        with self.database.session() as session:
            seed_companies(session, self.settings.seed_dir)
        if embedder is None and self.settings.semantic_enabled:
            embedder = Embedder(self.settings)
        self.embedder = embedder
        self.model = model if model is not None else make_model(self.settings)
        self.classifier = classifier or make_classifier(self.settings)
        self.importer = Importer(self.settings, self.database, embedder, ocr_factory)

    # ------------------------------------------------------------ companies

    def companies(self, query: str = "") -> list[Company]:
        with self.database.session() as session:
            return search_companies(session, query)

    def company(self, symbol: str) -> Company:
        with self.database.session() as session:
            return get_company(session, symbol)

    def expected_years(self, today: date | None = None) -> list[int]:
        """The last five completed fiscal years. Annual reports are due by
        September, so a year counts from October."""
        today = today or india_now().date()
        last = today.year if today.month >= 10 else today.year - 1
        return list(range(last - 4, last + 1))

    def coverage(self, query: str = "") -> list[Coverage]:
        """Counted from stored reports. Being in the catalogue adds nothing."""
        expected = self.expected_years()
        with self.database.session() as session:
            companies = search_companies(session, query)
            reports = session.scalars(select(Report).where(Report.is_synthetic.is_(False))).all()
        by_company: dict[int, list[Report]] = {}
        for report in reports:
            by_company.setdefault(report.company_id, []).append(report)
        result = []
        for company in companies:
            mine = by_company.get(company.id, [])
            good = [r for r in mine if r.status in ("ready", "needs_review") and not r.superseded]
            annual = sorted({r.fiscal_year for r in good
                             if r.filing_type in ("annual_report", "annual_results") and r.fiscal_year})
            quarterly = sum(r.filing_type == "quarterly_results" for r in good)
            waiting = sum(r.status in ("quarantined", "needs_review") for r in mine)
            missing = [y for y in expected if y not in annual]
            status = ("No reports" if not mine else "Needs review" if waiting and not good
                      else "Complete" if not missing else "Partial")
            result.append(Coverage(company.symbol, company.name, company.profile, annual, missing,
                                   quarterly, waiting, status))
        return result

    # ------------------------------------------------------------ reports

    def reports(self, symbol: str | None = None, status: str | None = None,
                filing_type: str | None = None) -> list[Report]:
        with self.database.session() as session:
            statement = select(Report).order_by(Report.company_id, Report.period_end.desc(), Report.id)
            if symbol:
                statement = statement.where(Report.company_id == get_company(session, symbol).id)
            if status:
                statement = statement.where(Report.status == status)
            if filing_type:
                statement = statement.where(Report.filing_type == filing_type)
            reports = list(session.scalars(statement))
            for report in reports:
                _ = report.company.symbol
            return reports

    def report(self, report_id: int) -> Report:
        with self.database.session() as session:
            report = get_report(session, report_id)
            _ = report.company.symbol
            return report

    def import_file(self, path: Path, request: ImportRequest) -> Report:
        return self.report(self.importer.run(Path(path), request))

    def import_bytes(self, data: bytes, request: ImportRequest) -> Report:
        from .extraction.reader import check_signature

        self.company(request.symbol)  # refuse an unknown company before touching the file
        check_signature(data, self.settings)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "upload.pdf"
            path.write_bytes(data)
            return self.import_file(path, request)

    def import_url(self, url: str, request: ImportRequest) -> Report:
        self.company(request.symbol)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "download.pdf"
            download(url, path, self.settings)
            request.source_url = url
            return self.import_file(path, request)

    def delete_report(self, report_id: int) -> None:
        self.importer.delete(report_id)

    def release_report(self, report_id: int, reason: str, corrected_edition: bool = False) -> None:
        self.importer.release(report_id, reason, corrected_edition)

    def reread(self, symbols: set[str] | None = None):
        """Read the stored PDFs again, for example after the code that reads them has improved.

        Yields (report title, result). A report with your own corrections is left alone.
        """
        with self.database.session() as session:
            corrected = set(session.scalars(select(Fact.report_id).join(FactHistory, Fact.id == FactHistory.fact_id)))
            # A corrected edition replaces the first one, so the editions of a period are read together.
            periods: dict[tuple, list] = {}
            for r in session.scalars(select(Report).order_by(Report.id)):
                if not symbols or r.company.symbol in symbols:
                    periods.setdefault((r.company_id, r.filing_type, r.period_end or r.id), []).append(
                        (r.id, r.title, r.checksum, ImportRequest(
                            r.company.symbol, r.filing_type, r.fiscal_year, r.period_end, r.published_on,
                            r.source_url, r.source_file, bool(r.supersedes_id))))
        folder = self.settings.var_dir / "reread"  # a PDF stays here if you stop the command half way
        folder.mkdir(exist_ok=True)
        for editions in periods.values():
            if any(report_id in corrected for report_id, *_ in editions):
                for _, title, *_ in editions:
                    yield title, "left as it is, because it has corrections that you made"
                continue
            copies = [Path(shutil.copy(self.settings.pdf_dir / f"{checksum}.pdf", folder))
                      for _, _, checksum, _ in editions]
            for report_id, *_ in editions:
                self.delete_report(report_id)
            for (_, title, _, request), copy in zip(editions, copies, strict=True):
                try:
                    report = self.import_file(copy, request)
                except ArthanetraError as error:
                    yield title, f"failed: {error} The PDF was kept as {copy}"
                    continue
                copy.unlink()
                with self.database.session() as session:
                    for item in session.scalars(select(BatchItem).where(BatchItem.source_url == request.source_url)):
                        item.status = "imported" if report.status == "ready" else report.status
                        item.detail, item.report_id = report.status_note, report.id
                yield title, f"{report.status}. {report.status_note}".strip()

    def fetch_new_results(self):
        """Look in BSE's feed for results and annual reports that were filed today, and read them.

        The feed also names the days of coming board meetings. Yields (filing, status).
        """
        feed, codes = fetch_feed(self.settings), scrip_codes(self.settings.seed_dir)
        with self.database.session() as session:
            events.store(session, events.read_meetings(feed, codes))
        for filing, status in import_filings(self.importer, self.database, read_feed(feed, codes)):
            if status == "imported" and filing.filing_type == "annual_report":
                self.report_tone(filing.symbol)  # now, so that it is saved for the other copies of the app too
            yield filing, status

    def update_events(self) -> int:
        """Read BSE's Daily Bulletins of the last week that were not read yet. Returns how many."""
        return events.update_bulletins(self.database, self.settings, scrip_codes(self.settings.seed_dir),
                                       india_now().date())

    def coming_events(self) -> list[tuple[Company, Event]]:
        with self.database.session() as session:
            return events.coming(session, india_now().date())

    def results_season(self) -> events.Season:
        with self.database.session() as session:
            return events.season(session, india_now().date())

    def skip_filings(self, urls: list[str]) -> None:
        remember(self.database, urls)

    def load_starter(self) -> int:
        """Add the figures that come with the app, if they are not stored yet."""
        return starter.load(self.database, self.settings.seed_dir / "starter")

    def update_starter(self) -> int:
        """Add the filings that were collected on GitHub since this copy of the app was made."""
        try:
            return starter.update(self.database, self.settings)
        except (BlockedSource, InvalidDocument):
            return 0  # today's filings still come straight from BSE

    def batch(self, symbols: set[str] | None = None, retry: bool = False):
        manifest = read_manifest(self.settings.seed_dir / "source_manifest.csv")
        for symbol in {r.symbol for r in manifest} | (symbols or set()):
            self.company(symbol)
        return run_batch(self.importer, self.database, manifest, symbols, retry)

    def batch_status(self) -> list[BatchItem]:
        with self.database.session() as session:
            return list(session.scalars(select(BatchItem).order_by(BatchItem.symbol, BatchItem.id)))

    def build_index(self) -> int:
        """Create any missing vectors, for example after installing the model."""
        with self.database.session() as session:
            ids = list(session.scalars(select(Report.id)))
        return sum(self.importer.embed_report(i) for i in ids)

    # ------------------------------------------------------------ evidence

    def fact(self, fact_id: int) -> Fact:
        with self.database.session() as session:
            fact = session.get(Fact, fact_id)
            if fact is None:
                raise NotFound("That figure does not exist.")
            _ = fact.report.company.symbol
            return fact

    def passage(self, passage_id: int) -> Passage:
        with self.database.session() as session:
            passage = session.get(Passage, passage_id)
            if passage is None:
                raise NotFound("That passage does not exist.")
            _ = passage.report.company.symbol
            return passage

    def page_image(self, report_id: int, page: int,
                   boxes: list[tuple[float, float, float, float]] | None = None, dpi: int = 110) -> bytes:
        report = self.report(report_id)
        if not 1 <= page <= report.page_count:
            raise NotFound(f"This report has {report.page_count} pages.")
        return highlighted_png(self.stored_pdf(report), page, boxes or [], dpi)

    def stored_pdf(self, report: Report) -> Path:
        """The PDF of a report. It is downloaded from its source the first time that it is needed."""
        path = pdf_path(self.settings, report)
        if not path.exists():
            if not report.source_url:
                raise NotFound("The PDF of this report is not on this computer.")
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "report.pdf"
                download_report(report.source_url, target, self.settings)
                if checksum_of(target) != report.checksum:
                    raise InvalidDocument("The file at the source is no longer the one that was read.")
                shutil.move(target, path)
        return path

    def _latest_annual(self, session, company_id: int) -> Report | None:
        return session.scalar(select(Report).where(
            Report.company_id == company_id, Report.filing_type == "annual_report",
            Report.status.in_(("ready", "needs_review")), Report.superseded.is_(False))
            .order_by(Report.period_end.desc(), Report.id.desc()).limit(1))

    def has_text(self, symbol: str) -> bool:
        """True when the words of the latest annual report are stored, so that they can be searched."""
        with self.database.session() as session:
            report = self._latest_annual(session, get_company(session, symbol).id)
            return report is None or session.scalar(
                select(Passage.id).where(Passage.report_id == report.id).limit(1)) is not None

    def fetch_text(self, symbol: str) -> None:
        """Download the latest annual report and store its words for searching."""
        with self.database.session() as session:
            report = self._latest_annual(session, get_company(session, symbol).id)
        if report:
            self.importer.add_text(report.id, self.stored_pdf(report))

    def evidence_image(self, kind: str, item_id: int, dpi: int = 110) -> bytes:
        if kind == "fact":
            f = self.fact(item_id)
            boxes = [(f.x0, f.y0, f.x1, f.y1), (f.label_x0, f.y0, f.label_x0 + 2, f.y1)]
            return self.page_image(f.report_id, f.page_index, boxes[:1], dpi)
        if kind == "passage":
            p = self.passage(item_id)
            return self.page_image(p.report_id, p.page_index, [(p.x0, p.y0, p.x1, p.y1)], dpi)
        raise NotFound("Evidence is either a fact or a passage.")

    def report_facts(self, report_id: int) -> list[Fact]:
        with self.database.session() as session:
            get_report(session, report_id)
            return list(session.scalars(select(Fact).where(Fact.report_id == report_id).order_by(
                Fact.page_index, Fact.y0, Fact.x0)))

    # ------------------------------------------------------------ review

    def review_queue(self, symbol: str | None = None) -> list[Fact]:
        with self.database.session() as session:
            statement = (select(Fact).join(Report).where(Fact.review_status == "needs_review")
                         .order_by(Report.id, Fact.page_index, Fact.y0))
            if symbol:
                statement = statement.where(Fact.company_id == get_company(session, symbol).id)
            facts = list(session.scalars(statement))
            for fact in facts:
                _ = fact.report.company.symbol
            return facts

    def review(self, fact_id: int, action: str, reason: str, *, printed_value: Decimal | None = None,
               unit: str | None = None, scope: str | None = None, period_end: date | None = None,
               months: int | None = None) -> Fact:
        """approve | reject | correct. Every change is kept in the history."""
        reason = reason.strip()
        if not reason:
            raise InvalidDocument("Give a reason. It is stored in the change history.")
        with self.database.session() as session:
            fact = session.get(Fact, fact_id)
            if fact is None:
                raise NotFound("That figure does not exist.")
            old, changes = fact.value, []
            if action == "correct":
                if unit and fact.unit in ("crore", "unknown") and unit != fact.original_unit:
                    if unit not in UNITS_PER_CRORE:
                        raise InvalidDocument(f"Unknown unit: {unit!r}")
                    changes.append(f"unit {fact.original_unit} → {unit}")
                    fact.original_unit, fact.unit = unit, "crore"
                if scope in ("consolidated", "standalone") and scope != fact.scope:
                    changes.append(f"scope {fact.scope} → {scope}")
                    fact.scope = scope
                if period_end and period_end != fact.period_end:
                    changes.append(f"period {fact.period_end} → {period_end}")
                    fact.period_end = period_end
                if months is not None and months != fact.months:
                    changes.append(f"months {fact.months} → {months}")
                    fact.months = months
                if printed_value is not None:
                    fact.raw_value = printed_value
                from .extraction.statements import fiscal_year_of
                fact.fiscal_year = fiscal_year_of(fact.period_end, fact.months)
                if fact.raw_value is not None:
                    fact.value = (to_crore(fact.raw_value, fact.original_unit)
                                  if fact.unit == "crore" and fact.original_unit in UNITS_PER_CRORE
                                  else fact.raw_value)
                fact.review_status = "corrected"
            elif action == "approve":
                fact.review_status = "validated"
            elif action == "reject":
                fact.review_status = "rejected"
            else:
                raise InvalidDocument("The action must be approve, reject or correct.")
            if fact.review_status in ("validated", "corrected") and (
                    fact.period_end is None or fact.scope == "unknown" or fact.months < 0
                    or fact.original_unit == "unknown"):
                raise InvalidDocument("Set the missing period, scope or unit with a correction first.")
            detail = f"{reason} ({'; '.join(changes)})" if changes else reason
            add_history(session, fact, action, old, fact.value, detail)
            fact.review_note = detail
            refresh_status(session, fact.report)
            refresh_restatements(session, fact.company_id)
            clear_answers(session, fact.company_id)
            audit(session, "review", f"Figure {fact_id}: {action}")
        return self.fact(fact_id)

    def history(self, fact_id: int) -> list[FactHistory]:
        with self.database.session() as session:
            return list(session.scalars(select(FactHistory).where(
                FactHistory.fact_id == fact_id).order_by(FactHistory.id)))

    # ------------------------------------------------------------ one period against another

    def company_history(self, symbol: str) -> History:
        with self.database.session() as session:
            company = get_company(session, symbol)
            return History(company, trusted_facts(session, company))

    def summaries(self, months: int, against_year_ago: bool = True) -> list[Summary]:
        """The latest quarter or year of every company, in the order of their names."""
        with self.database.session() as session:
            companies = search_companies(session, "")
            facts: dict[int, list[Fact]] = {}
            for fact in all_trusted_facts(session, {*SALES.values(), *PROFIT.values()}):
                facts.setdefault(fact.company_id, []).append(fact)
        return [summary(History(c, facts.get(c.id, [])), months, against_year_ago) for c in companies]

    def version(self) -> tuple:
        """Changes whenever something new is stored, so that pages know when to reload."""
        with self.database.session() as session:
            return tuple(session.execute(select(
                select(func.count(Fact.id)).scalar_subquery(), select(func.max(Report.id)).scalar_subquery(),
                select(func.count(MarketDay.day)).scalar_subquery(),
                select(func.max(Headline.id)).scalar_subquery(),
                select(func.max(Event.changed_at)).scalar_subquery())).one())

    # ------------------------------------------------------------ figures

    def options(self, symbol: str) -> dict:
        """Scopes, period lengths and years that really exist for a company."""
        with self.database.session() as session:
            facts = trusted_facts(session, get_company(session, symbol))
        return {"scopes": sorted({f.scope for f in facts}),
                "months": sorted({f.months for f in facts if f.months}, reverse=True),
                "years": sorted({f.fiscal_year for f in facts if f.months == 12 and f.fiscal_year},
                                reverse=True)}

    def company_view(self, symbol: str, scope: str, months: int = 12) -> CompanyView:
        with self.database.session() as session:
            company = get_company(session, symbol)
            facts = trusted_facts(session, company)
        rows: dict[str, list[Point]] = {}
        for metric in metrics_for(company.profile):
            points = series(facts, metric.key, scope, metric_months(metric.key, months))
            if points:
                rows[metric.key] = points
        periods = sorted({p.period_end for key, points in rows.items() for p in points
                          if metric_months(key, months) == months})
        if periods:
            rows = {k: kept for k, v in rows.items() if (kept := [p for p in v if p.period_end in periods])}
        else:
            periods = sorted({p.period_end for v in rows.values() for p in v})
        calculated = {}
        for key in calculated_for(company.profile):
            values = {end: c for end in periods
                      if (c := calculate(facts, key, scope, months, end)) and c.result is not None}
            if values:
                calculated[key] = values
        return CompanyView(company, scope, months, rows, periods, calculated)

    def growth_of(self, points: list[Point]) -> dict[date, Calculation]:
        """Growth against the same date one year earlier, where it exists."""
        by_date = {(p.period_end.year, p.period_end.month): p for p in points}
        result = {}
        for p in points:
            before = by_date.get((p.period_end.year - 1, p.period_end.month))
            if before:
                result[p.period_end] = growth(p.fact.value, before.fact.value, p.fact.unit,
                                              p.label, before.label)
        return result

    def compare(self, symbols: list[str], fiscal_year: int, scope: str) -> tuple[list[Company], list[ComparisonRow]]:
        """Annual figures of two to four companies. Each is looked up on its own."""
        symbols = list(dict.fromkeys(s.strip().upper() for s in symbols))
        if not 2 <= len(symbols) <= 4:
            raise InvalidDocument("Choose two to four different companies.")
        if scope not in ("consolidated", "standalone"):
            raise InvalidDocument("The scope must be consolidated or standalone.")
        companies, tables = [], []
        for symbol in symbols:
            view = self.company_view(symbol, scope, 12)
            companies.append(view.company)
            tables.append(view)
        with self.database.session() as session:
            standards = {}
            for company in companies:
                standards[company.symbol] = {
                    f.report.reporting_standard for f in trusted_facts(session, company, scope=scope)
                    if f.fiscal_year == fiscal_year and not f.is_comparative}
        profiles = {c.profile for c in companies}
        keys: list[str] = []
        for company in companies:
            for metric in metrics_for(company.profile):
                if metric.key not in keys:
                    keys.append(metric.key)
        rows = []
        for key in keys:
            metric = BY_KEY[key]
            if profiles - metric.profiles and not any(key in v.rows for v in tables):
                continue
            cells = []
            for company, view in zip(companies, tables, strict=True):
                cells.append(self._cell(company, view, metric, fiscal_year, scope))
            if len(profiles & metric.profiles) and profiles - metric.profiles:
                # Someone in the group cannot have this metric, so nobody is ranked on it.
                for cell in cells:
                    if cell.value is not None:
                        cell.reason = "Not comparable: the other company uses a different definition."
                        cell.value, cell.shown = None, "Not comparable"
            currencies = {c.fact.currency for c in cells if c.fact and c.value is not None}
            if len(currencies) > 1:
                for cell in cells:
                    cell.reason, cell.value, cell.shown = "Different currencies.", None, "Not comparable"
            dates = {c.fact.period_end for c in cells if c.fact and c.value is not None}
            if len(dates) > 1:
                for cell in cells:
                    if cell.value is not None:
                        cell.reason = f"Different year ends ({cell.fact.period_end:%d %b %Y})."
                        cell.value, cell.shown = None, "Not comparable"
            if any(c.fact for c in cells):
                rows.append(ComparisonRow(key, metric.label, cells))
        if profiles == {"industrial"}:
            cells = []
            for company, view in zip(companies, tables, strict=True):
                found = next((c for end, c in view.calculated.get("net_margin", {}).items()
                              if end.year == fiscal_year), None)
                cells.append(ComparisonCell(company.symbol, found.result if found else None,
                                            found.text if found else "Not available",
                                            None if found else "Profit or revenue is missing.",
                                            calculation=found))
            rows.append(ComparisonRow("net_margin", metric_label("net_margin") + " (calculated)", cells))
        return companies, rows

    def _cell(self, company, view, metric, fiscal_year, scope) -> ComparisonCell:
        if company.profile not in metric.profiles:
            return ComparisonCell(company.symbol, None, "Not comparable",
                                  f"{company.name} reports as {PROFILE_WORDS[company.profile]}, "
                                  "which does not use this definition.")
        point = next((p for p in view.rows.get(metric.key, []) if p.fiscal_year == fiscal_year), None)
        if point is None:
            return ComparisonCell(company.symbol, None, "Not available",
                                  f"No validated {scope} figure for {fy_label(fiscal_year)}.")
        fact = point.fact
        if fact.value is None:
            return ComparisonCell(company.symbol, None, "Not reported", "The report shows a dash.", fact)
        note = "Another report shows a different value." if point.others else None
        return ComparisonCell(company.symbol, fact.value,
                              format_value(fact.value, fact.unit, fact.currency), note, fact)

    # ------------------------------------------------------------ questions

    def ask(self, symbol: str, question: str, filters: Filters | None = None) -> Answer:
        with self.database.session() as session:
            return answer(session, get_company(session, symbol), question, filters or Filters(),
                          self.embedder, self.model)

    def main_scope(self, symbol: str, question: str) -> str | None:
        """The whole group, unless the question says something else or there are no group figures."""
        if re.search(r"(?i)standalone|consolidated|parent|group", question):
            return None
        scopes = self.options(symbol)["scopes"]
        return next((s for s in ("consolidated", "standalone") if s in scopes), None)

    # ------------------------------------------------------------ share price and tone

    def update_prices(self, days: int = 380):
        return update_prices(self.database, self.settings, days)

    def missing_price_days(self) -> int:
        return len(missing_days(self.database))

    def prices_stage(self) -> int:
        """0: prices are missing, 1: a year can be compared, 2: every day is there, except perhaps the newest."""
        if self.missing_price_days() <= 5:
            return 2
        with self.database.session() as session:
            first = session.scalar(select(func.min(MarketDay.day)).where(MarketDay.status == "stored"))
        return int(first is not None and (india_now().date() - first).days > 370)

    def last_price_day(self) -> date | None:
        with self.database.session() as session:
            return session.scalar(select(func.max(MarketDay.day)).where(MarketDay.status == "stored"))

    def stock(self, symbol: str) -> StockAnalysis:
        with self.database.session() as session:
            company = get_company(session, symbol)
            return analyse(stored_prices(session, company.id),
                           confirmed_changes(self.settings.seed_dir, company.symbol))

    def key_ratios(self, symbol: str) -> tuple[str, list[Calculation]]:
        """Growth, profitability and debt from the latest annual figures. Returns (period, ratios)."""
        with self.database.session() as session:
            company = get_company(session, symbol)
            facts = trusted_facts(session, company)
        profit_key = "bank_net_profit" if company.profile == "bank" else "profit_for_year"
        scope = next((s for s in ("consolidated", "standalone")
                      if any(f.metric_key == profit_key and f.scope == s and f.months == 12 for f in facts)), None)
        if scope is None:
            return "", []
        end = max(f.period_end for f in facts
                  if f.metric_key == profit_key and f.scope == scope and f.months == 12)

        def at(key: str, years_back: int = 0) -> Fact | None:
            return next((p.fact for p in series(facts, key, scope, metric_months(key, 12))
                         if (p.period_end.year, p.period_end.month) == (end.year - years_back, end.month)), None)

        def value(fact: Fact | None) -> Decimal | None:
            return fact.value if fact else None

        result = []

        def add(calculation: Calculation, name: str, *used: Fact | None) -> None:
            calculation.name, calculation.fact_ids = name, [f.id for f in used if f]
            if calculation.result is not None or all(used):
                result.append(calculation)

        now_label, then_label = period_label(end, 12), fy_label(end.year - 1)
        sales = {"bank": "bank_interest_earned", "insurer": "total_income"}.get(
            company.profile, "revenue_from_operations")
        for key in (sales, profit_key):
            add(growth(value(at(key)), value(at(key, 1)), "crore", now_label, then_label),
                f"{metric_label(key)}, growth", at(key), at(key, 1))
        profit, equity = at(profit_key), at("total_equity")
        if company.profile == "industrial":
            add(ratio("", "Profit for the period", value(profit), "Revenue from operations", value(at(sales))),
                "Net margin", profit, at(sales))
            add(ratio("", "Cash flow from operating activities", value(at("cash_flow_operating")),
                      "Profit for the period", value(profit)),
                "Cash generated for each ₹100 of profit", at("cash_flow_operating"), profit)
        add(ratio("", "Profit for the period", value(profit), "Total equity", value(equity)),
            "Return on equity", profit, equity)
        if company.profile == "industrial":
            # With only one of the two rows, the debt could look far smaller than it is.
            debt = [at("borrowings_non_current"), at("borrowings_current")]
            if all(debt):
                add(ratio("", "Borrowings", sum((f.value or Decimal(0) for f in debt), Decimal(0)), "Total equity",
                          value(equity),
                          percent=False), "Borrowings to equity", *debt, equity)
        if company.profile == "bank":
            npa = at("bank_gross_npa_pct")
            if npa and npa.value is not None:
                result.append(Calculation("Gross NPA ratio", "As reported", {}, npa.value,
                                          f"{npa.value:f}%", fact_ids=[npa.id]))
        return f"{now_label}, {scope}", result

    def price_to_earnings(self, symbol: str, stock: StockAnalysis) -> Calculation | None:
        """Latest price divided by the last reported yearly earnings per share."""
        if stock.last is None:
            return None
        with self.database.session() as session:
            facts = trusted_facts(session, get_company(session, symbol), "eps_basic")
        points = (series(facts, "eps_basic", "consolidated", 12) or series(facts, "eps_basic", "standalone", 12))
        if not points or points[-1].fact.value is None:
            return Calculation("Price to earnings", "", {}, None, "Not available",
                               "No checked yearly earnings per share is stored.")
        point = points[-1]
        result = ratio("Price to earnings", f"Price on {stock.last.day:%d %b %Y}", stock.last.close,
                       f"Basic earnings per share, {point.scope}, {point.label}", point.fact.value, "per_share",
                       percent=False)
        result.fact_ids = [point.fact.id]
        why = None
        if (stock.last.day - point.period_end).days > 548:
            why = f"The latest stored earnings are for {point.label}, which is too old to compare with today's price."
        elif stock.last_event and stock.last_event > point.period_end:
            why = "The number of shares changed after these earnings were reported."
        elif stock.bars[0].day > point.period_end:
            why = "Prices are not stored back to the end of that year, so a share split could be missed."
        if why:
            result.result, result.text, result.reason_unavailable = None, "Not available", why
        return result

    def report_tone(self, symbol: str) -> ReportTone | None:
        """Tone of the business commentary in the latest usable annual report."""
        with self.database.session() as session:
            company = get_company(session, symbol)
            report = self._latest_annual(session, company.id)
            if report is None:
                return None
            return tone_of_report(session, report, self.classifier, self.settings.sentiment_max_sentences)

    def update_news(self, symbol: str) -> int:
        """Ask the GDELT news index for recent headlines. Sends only the company's name."""
        with self.database.session() as session:
            company = get_company(session, symbol)
            count = fetch_headlines(session, company, self.settings)
            audit(session, "news", f"{company.symbol}: {count} headlines")
            return count

    def news_tone(self, symbol: str) -> NewsTone:
        with self.database.session() as session:
            company = get_company(session, symbol)
            headlines = list(session.scalars(select(Headline).where(
                Headline.company_id == company.id).order_by(Headline.published_at.desc(), Headline.id)))
            name, symbol = search_name(company.name), company.symbol
        labels = []
        for headline in headlines:
            called = name if name.lower() in headline.title.lower() else symbol
            labels += [label for label, _ in self.classifier.classify([headline.title], called)]
        return NewsTone(self.classifier.name, {k: labels.count(k) for k in LABELS},
                        list(zip(headlines, labels, strict=True)))

    def counts(self) -> dict[str, int]:
        with self.database.session() as session:
            return {name: session.scalar(select(func.count()).select_from(table)) or 0
                    for name, table in (("reports", Report), ("facts", Fact), ("passages", Passage))}

    def close(self) -> None:
        self.database.close()


__all__ = ["Arthanetra", "FILING_TYPES", "Filters", "ImportRequest", "format_value", "fy_label",
           "metric_label", "period_label"]
