"""HTTP API. Interactive documentation is at http://127.0.0.1:8000/docs"""

# No `from __future__ import annotations` here: FastAPI must see real types.

from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import __version__
from .auth import AdminAuth
from .config import Settings, get_settings
from .db import Fact, Report
from .errors import ArthanetraError, InvalidDocument
from .export import view_csv, view_html
from .ingest import ImportRequest
from .numbers import format_value
from .qa import Filters
from .service import Arthanetra

Scope = Literal["consolidated", "standalone"]
Filing = Literal["annual_report", "annual_results", "quarterly_results"]


class Login(BaseModel):
    password: str = Field(max_length=200)


class Question(BaseModel):
    symbol: str = Field(max_length=20)
    question: str = Field(min_length=3, max_length=500)
    scope: Scope | None = None
    fiscal_year: int | None = Field(None, ge=2000, le=2100)


class UrlImport(BaseModel):
    symbol: str = Field(max_length=20)
    url: str = Field(max_length=2000)
    filing_type: Filing = "annual_report"
    fiscal_year: int | None = Field(None, ge=2000, le=2100)
    published_on: date | None = None
    corrected_edition: bool = False


class Review(BaseModel):
    action: Literal["approve", "reject", "correct"]
    reason: str = Field(min_length=1, max_length=500)
    printed_value: Decimal | None = None
    unit: Literal["crore", "lakh", "million", "thousand", "rupee"] | None = None
    scope: Scope | None = None
    period_end: date | None = None


class Release(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    corrected_edition: bool = False


def report_json(r: Report) -> dict:
    return {"id": r.id, "symbol": r.company.symbol, "title": r.title, "filing_type": r.filing_type,
            "fiscal_year": r.fiscal_year, "period_end": r.period_end, "published_on": r.published_on,
            "reporting_standard": r.reporting_standard, "source_url": r.source_url,
            "source_file": r.source_file, "checksum": r.checksum, "page_count": r.page_count,
            "imported_at": r.imported_at, "status": r.status, "status_note": r.status_note,
            "superseded": r.superseded, "synthetic": r.is_synthetic}


def fact_json(f: Fact) -> dict:
    return {"id": f.id, "report_id": f.report_id, "metric": f.metric_key, "row_label": f.row_label,
            "scope": f.scope, "period_end": f.period_end, "months": f.months, "fiscal_year": f.fiscal_year,
            "value": None if f.value is None else format(f.value, "f"), "unit": f.unit,
            "currency": f.currency, "shown": format_value(f.value, f.unit, f.currency),
            "original_text": f.raw_text, "original_unit": f.original_unit, "pdf_page": f.page_index,
            "printed_page": f.printed_page, "box": [f.x0, f.y0, f.x1, f.y1], "extraction": f.method,
            "review_status": f.review_status, "review_note": f.review_note, "restated": f.restated}


def create_app(settings: Settings | None = None, service: Arthanetra | None = None) -> FastAPI:
    settings = settings or (service.settings if service else get_settings())
    owned = service is None
    holder = {"service": service}
    auth = AdminAuth(settings)

    @asynccontextmanager
    async def lifespan(_app):
        holder["service"] = holder["service"] or Arthanetra(settings)
        yield
        if owned:
            holder["service"].close()

    app = FastAPI(title="ARTHANETRA", version=__version__, lifespan=lifespan,
                  description="Figures and passages from published Indian corporate reports, with evidence.")

    def core() -> Arthanetra:
        return holder["service"]

    def admin(authorization: Annotated[str | None, Header()] = None) -> None:
        auth.check((authorization or "").removeprefix("Bearer ").strip())

    Core = Annotated[Arthanetra, Depends(core)]
    Admin = Depends(admin)

    @app.exception_handler(ArthanetraError)
    async def known_error(_request: Request, error: ArthanetraError):
        return JSONResponse({"error": error.code, "message": str(error)}, status_code=error.http_status)

    @app.middleware("http")
    async def safe_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health(service: Core):
        return {"status": "ok", "version": __version__, **service.counts()}

    # Reading. {symbol} accepts M%26M for M&M.
    @app.get("/companies")
    def companies(service: Core, q: Annotated[str, Query(max_length=100)] = ""):
        return [vars(c) for c in service.coverage(q)]

    @app.get("/companies/{symbol}")
    def company(symbol: str, service: Core):
        c = service.company(symbol)
        return {"symbol": c.symbol, "name": c.name, "profile": c.profile, **service.options(symbol)}

    @app.get("/companies/{symbol}/figures")
    def figures(symbol: str, service: Core, scope: Scope = "consolidated", months: int = 12):
        view = service.company_view(symbol, scope, months)
        return {"symbol": view.company.symbol, "scope": scope, "periods": view.periods,
                "metrics": {key: [{"period": p.label, **fact_json(p.fact),
                                   "other_values": [fact_json(o) for o in p.others]} for p in points]
                            for key, points in view.rows.items()}}

    @app.get("/companies/{symbol}/export.csv", response_class=PlainTextResponse)
    def export_csv(symbol: str, service: Core, scope: Scope = "consolidated", months: int = 12):
        view = service.company_view(symbol, scope, months)
        return PlainTextResponse(view_csv(view), media_type="text/csv; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="arthanetra-{view.company.id}-{scope}.csv"'})

    @app.get("/companies/{symbol}/summary.html")
    def summary(symbol: str, service: Core, scope: Scope = "consolidated", months: int = 12):
        return Response(view_html(service.company_view(symbol, scope, months)), media_type="text/html")

    @app.get("/companies/{symbol}/stock")
    def stock(symbol: str, service: Core):
        found = service.stock(symbol)
        period, ratios = service.key_ratios(symbol)
        number = lambda v: None if v is None else format(v.quantize(Decimal("0.01")), "f")  # noqa: E731
        bar = lambda b, v: b and {"day": b.day, "price": number(v)}  # noqa: E731
        return {"symbol": service.company(symbol).symbol, "last": bar(found.last, found.last and found.last.close),
                "from": found.bars[0].day if found.bars else None,
                "change_percent": {k: number(v) for k, v in found.returns.items()},
                "high": bar(found.high, found.high and found.high.high),
                "low": bar(found.low, found.low and found.low.low),
                "yearly_volatility_percent": number(found.volatility),
                "deepest_fall_percent": number(found.deepest_fall), "notes": found.notes,
                "ratios_period": period, "ratios": [
                    {"name": c.name, "value": c.text, "formula": c.formula, "reason": c.reason_unavailable,
                     "fact_ids": c.fact_ids} for c in ratios],
                "limits": "Describes the past. Not a prediction or investment advice."}

    @app.get("/companies/{symbol}/sentiment")
    def sentiment(symbol: str, service: Core):
        tone, news = service.report_tone(symbol), service.news_tone(symbol)
        return {"symbol": service.company(symbol).symbol, "method": news.model,
                "news": {"counts": news.counts, "headlines": [
                    {"title": h.title, "tone": label, "url": h.url, "site": h.site, "published_at": h.published_at}
                    for h, label in news.items]},
                "report": tone and {"report_id": tone.report.id, "title": tone.report.title, "counts": tone.counts,
                                    "positive": [vars(i) for i in tone.positive],
                                    "negative": [vars(i) for i in tone.negative]}}

    @app.get("/compare")
    def compare(service: Core, symbols: Annotated[list[str], Query()], fiscal_year: int,
                scope: Scope = "consolidated"):
        found, rows = service.compare(symbols, fiscal_year, scope)
        return {"companies": [c.symbol for c in found], "fiscal_year": fiscal_year, "scope": scope,
                "rows": [{"metric": r.metric_key, "label": r.label, "cells": [
                    {"symbol": c.symbol, "shown": c.shown, "reason": c.reason,
                     "value": None if c.value is None else format(c.value, "f"),
                     "fact_id": c.fact.id if c.fact else None} for c in r.cells]} for r in rows]}

    @app.get("/reports")
    def reports(service: Core, symbol: str | None = None, status: str | None = None):
        return [report_json(r) for r in service.reports(symbol, status)]

    @app.get("/reports/{report_id}")
    def report(report_id: int, service: Core):
        return {**report_json(service.report(report_id)),
                "figures": [fact_json(f) for f in service.report_facts(report_id)]}

    @app.get("/reports/{report_id}/pages/{page}.png")
    def page(report_id: int, page: int, service: Core):
        return Response(service.page_image(report_id, page), media_type="image/png")

    @app.get("/evidence/{kind}/{item_id}.png")
    def evidence(kind: Literal["fact", "passage"], item_id: int, service: Core):
        return Response(service.evidence_image(kind, item_id), media_type="image/png")

    @app.post("/ask")
    def ask(body: Question, service: Core):
        return service.ask(body.symbol, body.question, Filters(body.scope, body.fiscal_year)).as_dict()

    # Administration
    @app.post("/admin/login")
    def login(body: Login):
        return {"token": auth.login(body.password), "minutes": settings.session_minutes}

    @app.post("/admin/reports", dependencies=[Admin], status_code=201)
    def upload(service: Core, symbol: Annotated[str, Form(max_length=20)],
               file: Annotated[UploadFile, File()], filing_type: Annotated[Filing, Form()] = "annual_report",
               fiscal_year: Annotated[int | None, Form()] = None,
               corrected_edition: Annotated[bool, Form()] = False):
        limit = settings.max_pdf_mb * 1024 * 1024
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise InvalidDocument(f"This PDF is larger than the {settings.max_pdf_mb} MB limit.")
        return report_json(service.import_bytes(data, ImportRequest(
            symbol, filing_type, fiscal_year, file_name=(file.filename or "upload.pdf")[:200],
            corrected_edition=corrected_edition)))

    @app.post("/admin/reports/from-url", dependencies=[Admin], status_code=201)
    def from_url(body: UrlImport, service: Core):
        return report_json(service.import_url(body.url, ImportRequest(
            body.symbol, body.filing_type, body.fiscal_year, published_on=body.published_on,
            corrected_edition=body.corrected_edition)))

    @app.post("/admin/news/{symbol}", dependencies=[Admin])
    def update_news(symbol: str, service: Core):
        return {"headlines": service.update_news(symbol)}

    @app.delete("/admin/reports/{report_id}", dependencies=[Admin], status_code=204)
    def delete(report_id: int, service: Core):
        service.delete_report(report_id)

    @app.post("/admin/reports/{report_id}/release", dependencies=[Admin])
    def release(report_id: int, body: Release, service: Core):
        service.release_report(report_id, body.reason, body.corrected_edition)
        return report_json(service.report(report_id))

    @app.get("/admin/review", dependencies=[Admin])
    def review_queue(service: Core, symbol: str | None = None):
        return [fact_json(f) for f in service.review_queue(symbol)]

    @app.post("/admin/review/{fact_id}", dependencies=[Admin])
    def review(fact_id: int, body: Review, service: Core):
        return fact_json(service.review(fact_id, body.action, body.reason, printed_value=body.printed_value,
                                        unit=body.unit, scope=body.scope, period_end=body.period_end))

    @app.get("/admin/review/{fact_id}/history", dependencies=[Admin])
    def history(fact_id: int, service: Core):
        return [{"at": h.changed_at, "action": h.action, "reason": h.reason,
                 "old": None if h.old_value is None else format(h.old_value, "f"),
                 "new": None if h.new_value is None else format(h.new_value, "f")}
                for h in service.history(fact_id)]

    return app
