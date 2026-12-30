"""SQLite schema (SQLAlchemy). See docs/data-dictionary.md for each column."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from sqlalchemy.types import TypeDecorator

TRUSTED = ("validated", "corrected")  # the review states of figures that the app may show


INDIA = timezone(timedelta(hours=5, minutes=30))


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def india_now() -> datetime:
    """The time in India, also when the app runs on a computer in another country."""
    return datetime.now(INDIA)


class ExactDecimal(TypeDecorator):
    """Store Decimal as text, because SQLite would otherwise use a float."""

    impl = String(48)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else format(Decimal(value), "f")

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    profile: Mapped[str] = mapped_column(String(20))
    reports: Mapped[list[Report]] = relationship(back_populates="company")


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    filing_type: Mapped[str] = mapped_column(String(30))  # annual_report | quarterly_results
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    period_end: Mapped[date | None] = mapped_column(Date)
    published_on: Mapped[date | None] = mapped_column(Date)
    reporting_standard: Mapped[str] = mapped_column(String(40), default="Not stated")
    source_url: Mapped[str | None] = mapped_column(Text)
    source_file: Mapped[str | None] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64), unique=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # ready | needs_review | quarantined | failed
    status: Mapped[str] = mapped_column(String(20))
    status_note: Mapped[str] = mapped_column(Text, default="")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    supersedes_id: Mapped[int | None] = mapped_column(Integer)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_pages: Mapped[int] = mapped_column(Integer, default=0)
    unread_pages: Mapped[int] = mapped_column(Integer, default=0)
    company: Mapped[Company] = relationship(back_populates="reports")
    facts: Mapped[list[Fact]] = relationship(
        back_populates="report", cascade="all, delete-orphan", passive_deletes=True)
    passages: Mapped[list[Passage]] = relationship(
        back_populates="report", cascade="all, delete-orphan", passive_deletes=True)


class Fact(Base):
    __tablename__ = "facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    metric_key: Mapped[str] = mapped_column(String(60))
    row_label: Mapped[str] = mapped_column(Text)
    heading: Mapped[str] = mapped_column(Text, default="")
    statement: Mapped[str] = mapped_column(String(20))
    scope: Mapped[str] = mapped_column(String(20))  # consolidated | standalone | unknown
    scope_basis: Mapped[str] = mapped_column(String(20), default="stated")
    period_end: Mapped[date | None] = mapped_column(Date)
    months: Mapped[int] = mapped_column(Integer)  # 12 annual, 3 quarter, 0 = as at a date
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    original_unit: Mapped[str] = mapped_column(String(20))
    raw_text: Mapped[str] = mapped_column(String(60))
    raw_value: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    value: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    unit: Mapped[str] = mapped_column(String(20))  # crore | per_share | percent
    page_index: Mapped[int] = mapped_column(Integer)  # one-based PDF page
    printed_page: Mapped[str | None] = mapped_column(String(20))
    x0: Mapped[float] = mapped_column(Float)
    y0: Mapped[float] = mapped_column(Float)
    x1: Mapped[float] = mapped_column(Float)
    y1: Mapped[float] = mapped_column(Float)
    label_x0: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(20))  # direct_text | embedded_ocr | ocr
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    is_comparative: Mapped[bool] = mapped_column(Boolean, default=False)
    restated: Mapped[bool] = mapped_column(Boolean, default=False)
    # validated | needs_review | corrected | rejected
    review_status: Mapped[str] = mapped_column(String(20))
    review_note: Mapped[str] = mapped_column(Text, default="")
    report: Mapped[Report] = relationship(back_populates="facts")
    history: Mapped[list[FactHistory]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True)
    __table_args__ = (
        Index("ix_fact_lookup", "company_id", "metric_key", "scope", "months", "period_end"),
    )


class FactHistory(Base):
    __tablename__ = "fact_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    fact_id: Mapped[int] = mapped_column(ForeignKey("facts.id", ondelete="CASCADE"), index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    action: Mapped[str] = mapped_column(String(20))
    old_value: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    new_value: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    reason: Mapped[str] = mapped_column(Text)


class Passage(Base):
    __tablename__ = "passages"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    page_index: Mapped[int] = mapped_column(Integer)
    printed_page: Mapped[str | None] = mapped_column(String(20))
    heading: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(20), default="unknown")
    method: Mapped[str] = mapped_column(String(20), default="direct_text")
    suspicious: Mapped[bool] = mapped_column(Boolean, default=False)
    x0: Mapped[float] = mapped_column(Float)
    y0: Mapped[float] = mapped_column(Float)
    x1: Mapped[float] = mapped_column(Float)
    y1: Mapped[float] = mapped_column(Float)
    report: Mapped[Report] = relationship(back_populates="passages")


class Embedding(Base):
    __tablename__ = "embeddings"
    passage_id: Mapped[int] = mapped_column(
        ForeignKey("passages.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    vector: Mapped[bytes] = mapped_column(LargeBinary)


class AnswerCache(Base):
    """Language-model answers. Keyed by company, and tied to every cited report."""

    __tablename__ = "answer_cache"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    cache_key: Mapped[str] = mapped_column(String(64))
    answer_json: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("company_id", "cache_key"),)


class BatchItem(Base):
    __tablename__ = "batch_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_url: Mapped[str] = mapped_column(Text, unique=True)
    symbol: Mapped[str] = mapped_column(String(20))
    # imported | needs_review | quarantined | duplicate | failed
    status: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str] = mapped_column(Text, default="")
    report_id: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Price(Base):
    """One trading day on BSE, exactly as published. Not adjusted for share splits."""

    __tablename__ = "prices"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[Decimal] = mapped_column(ExactDecimal)
    high: Mapped[Decimal] = mapped_column(ExactDecimal)
    low: Mapped[Decimal] = mapped_column(ExactDecimal)
    close: Mapped[Decimal] = mapped_column(ExactDecimal)
    volume: Mapped[int] = mapped_column(Integer)


class MarketDay(Base):
    """Which daily price files were read, so an interrupted download can continue."""

    __tablename__ = "market_days"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    status: Mapped[str] = mapped_column(String(10))  # stored | closed


class Tone(Base):
    """The tone of one sentence of a report. Deleted with its passage."""

    __tablename__ = "tones"
    passage_id: Mapped[int] = mapped_column(ForeignKey("passages.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), index=True)
    sentence: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(String(10))  # positive | neutral | negative
    score: Mapped[float] = mapped_column(Float)


class Event(Base):
    """A day on which a company publishes results, decides on a dividend, or lists who gets one."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # results | decision | dividend
    day: Mapped[date] = mapped_column(Date, index=True)  # for a dividend: the record date
    amount: Mapped[str] = mapped_column(String(20), default="")  # rupees per share
    detail: Mapped[str] = mapped_column(Text, default="")
    announced_on: Mapped[date] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Bulletin(Base):
    """The days whose Daily Bulletin of BSE was read."""

    __tablename__ = "bulletins"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    source_url: Mapped[str] = mapped_column(Text, default="")  # empty: no bulletin on that day


class ToneSummary(Base):
    """What the page shows about the tone of a report, so that it needs no PDF."""

    __tablename__ = "tone_summaries"
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    counts: Mapped[str] = mapped_column(Text)  # JSON: {"positive": 120, ...}
    examples: Mapped[str] = mapped_column(Text)  # JSON: {"positive": [[sentence, page], ...], ...}


class Headline(Base):
    __tablename__ = "headlines"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    site: Mapped[str] = mapped_column(String(120))
    published_at: Mapped[datetime] = mapped_column(DateTime)
    __table_args__ = (UniqueConstraint("company_id", "url"),)


class AuditEntry(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    action: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text)


# Full-text index. Triggers keep it in step with `passages`, including deletes.
_FTS = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
        heading, text, content='passages', content_rowid='id', tokenize='porter unicode61')""",
    """CREATE TRIGGER IF NOT EXISTS passages_ai AFTER INSERT ON passages BEGIN
        INSERT INTO passages_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text);
    END""",
    """CREATE TRIGGER IF NOT EXISTS passages_ad AFTER DELETE ON passages BEGIN
        INSERT INTO passages_fts(passages_fts, rowid, heading, text)
        VALUES ('delete', old.id, old.heading, old.text);
    END""",
]


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 30})

        @event.listens_for(self.engine, "connect")
        def _pragmas(connection, _record):
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA secure_delete = ON")

        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            for statement in _FTS:
                connection.execute(text(statement))

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self._sessions() as session, session.begin():
            yield session

    def close(self) -> None:
        self.engine.dispose()
