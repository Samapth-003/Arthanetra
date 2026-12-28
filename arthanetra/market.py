"""Past share prices from BSE's public daily price files, and what they show.

This describes the past only. Nothing here predicts a price or suggests a trade.
"""

from __future__ import annotations

import csv
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select

from .config import Settings
from .db import Company, Database, MarketDay, Price, india_now
from .errors import InvalidDocument
from .fetch import download

SOURCE = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV"
ONE_YEAR = 365
# Price after a split or bonus issue, as a share of the price before it.
LONGEST_BREAK = 6  # days without trading. A longer gap means that price files are missing.
_SPLITS = [Decimal(a) / b for a, b in ((2, 3), (1, 2), (2, 5), (1, 3), (1, 4), (1, 5), (1, 6), (1, 10))]


def scrip_codes(seed_dir: Path) -> dict[str, str]:
    """BSE's stable number for each company. BSE itself is not listed on BSE."""
    with open(seed_dir / "bse_codes.csv", encoding="utf-8", newline="") as handle:
        return {row["scrip_code"]: row["symbol"] for row in csv.DictReader(handle)}


def confirmed_changes(seed_dir: Path, symbol: str) -> dict[date, tuple[Decimal, str]]:
    """Splits and bonus issues checked by hand: date -> (price factor, description)."""
    with open(seed_dir / "share_changes.csv", encoding="utf-8", newline="") as handle:
        return {date.fromisoformat(r["ex_date"]): (Decimal(r["old_shares"]) / Decimal(r["new_shares"]), r["note"])
                for r in csv.DictReader(handle) if r["symbol"] == symbol}


def read_price_file(path: Path, day: date, codes: dict[str, str]) -> dict[str, dict]:
    """Prices of catalogue companies in one daily file, by symbol."""
    found = {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            symbol = codes.get(row.get("FinInstrmId", ""))
            if not symbol or row.get("FinInstrmTp") != "STK":
                continue
            if row["TradDt"] != day.isoformat():
                raise InvalidDocument(f"The price file for {day} contains data for {row['TradDt']}.")
            try:
                values = {name: Decimal(row[column]) for name, column in (
                    ("open", "OpnPric"), ("high", "HghPric"), ("low", "LwPric"), ("close", "ClsPric"))}
                volume = int(Decimal(row["TtlTradgVol"]))
            except InvalidOperation:
                continue
            if min(values.values()) > 0:
                found[symbol] = {**values, "volume": volume}
    return found


def missing_days(database: Database, days: int = 380, today: date | None = None) -> list[date]:
    """Weekdays whose price file was not read yet: the last two weeks, then one day of every week, then the rest.

    After a fresh start the changes over a month and a year are known within about a minute.
    """
    today = today or india_now().date()
    with database.session() as session:
        known = set(session.scalars(select(MarketDay.day)))
    every = (today - timedelta(days=back) for back in range(days + 1))
    days_left = [day for day in every if day.weekday() < 5 and day not in known]
    return sorted(days_left, key=lambda day: 0 if (today - day).days <= 14 else 1 if day.weekday() == 2 else 2)


def update_prices(database: Database, settings: Settings, days: int = 380, today: date | None = None,
                  fetch=download) -> Iterator[tuple[date, str]]:
    """Read each missing weekday file. Yields (day, status) as it goes."""
    today = today or india_now().date()
    codes = scrip_codes(settings.seed_dir)
    with database.session() as session:
        ids = {c.symbol: c.id for c in session.scalars(select(Company))}
    empty_in_a_row = 0
    for day in missing_days(database, days, today):
        back = (today - day).days
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prices.csv"
            try:
                fetch(SOURCE.format(day=day), path, settings, starts_with=b"TradDt,", kind="price file", pause=1.0)
            except InvalidDocument:  # a holiday, or a file that is not published yet
                empty_in_a_row += 1
                if empty_in_a_row > 6:
                    raise InvalidDocument("BSE returned no price file for more than a week of trading "
                                          "days. The download was stopped.") from None
                if back > 3:
                    with database.session() as session:
                        session.add(MarketDay(day=day, status="closed"))
                yield day, "closed" if back > 3 else "not published"
                continue
            prices = read_price_file(path, day, codes)
        empty_in_a_row = 0
        with database.session() as session:
            session.add(MarketDay(day=day, status="stored"))
            session.add_all(Price(company_id=ids[s], day=day, **values) for s, values in prices.items())
        yield day, "stored"


# ---------------------------------------------------------------- analysis


@dataclass
class Bar:
    day: date
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


@dataclass
class StockAnalysis:
    bars: list[Bar] = field(default_factory=list)  # adjusted, oldest first
    returns: dict[str, Decimal | None] = field(default_factory=dict)  # percent
    high: Bar | None = None
    low: Bar | None = None
    volatility: Decimal | None = None  # percent a year
    deepest_fall: Decimal | None = None  # percent
    fall_from: date | None = None
    fall_to: date | None = None
    average_volume: int | None = None
    notes: list[str] = field(default_factory=list)
    last_event: date | None = None  # latest split, bonus or unexplained jump

    @property
    def last(self) -> Bar | None:
        return self.bars[-1] if self.bars else None

    @property
    def full_year(self) -> bool:
        return bool(self.bars) and (self.bars[-1].day - self.bars[0].day).days >= ONE_YEAR - 7


def adjusted(prices: list[Price], confirmed: dict[date, tuple[Decimal, str]] | None = None
             ) -> tuple[list[Bar], list[str], date | None]:
    """Make prices comparable across share splits and bonus issues.

    A 1:1 bonus halves the price in one night, although nobody lost money. If the
    opening price jumps to a simple fraction, earlier prices are scaled. Any other
    very large jump (such as a demerger) cannot be explained from prices alone, so
    earlier prices are left out instead of guessing.
    """
    factor, start, last_event = Decimal(1), 0, None
    factors = [Decimal(1)] * len(prices)
    notes: list[str] = []
    for i in range(len(prices) - 1, 0, -1):
        factors[i] = factor
        ratio = prices[i].open / prices[i - 1].close
        known = next((known for day, known in (confirmed or {}).items() if prices[i - 1].day < day <= prices[i].day),
                     None)
        if known:
            last_event = last_event or prices[i].day
            factor *= known[0]
            notes.append(f"{known[1]} on {prices[i].day:%d %b %Y}. Earlier prices were scaled to match.")
            continue
        closing = prices[i].close / prices[i - 1].close
        # A single odd opening trade is not an event: the price must still be far away at the close.
        if any(Decimal("0.85") <= r <= Decimal("1.25") for r in (ratio, closing)):
            continue
        if (prices[i].day - prices[i - 1].day).days > LONGEST_BREAK:
            start = i
            notes.append(f"The prices before {prices[i].day:%d %b %Y} are still being fetched.")
            break
        last_event = last_event or prices[i].day
        match = next((s for s in _SPLITS if abs(ratio / s - 1) <= Decimal("0.035")), None)
        if match is None:
            start = i
            notes.append(f"The price opened {abs(100 * (ratio - 1)):.0f}% {'lower' if ratio < 1 else 'higher'} on "
                         f"{prices[i].day:%d %b %Y}. This may be a demerger or other company event, so "
                         "earlier prices are not compared.")
            break
        factor *= match
        notes.append(f"The price changed to about {_fraction(match)} of its "
                     f"earlier level on {prices[i].day:%d %b %Y}, which looks like a share split or bonus "
                     "issue. Earlier prices were scaled to match.")
    if prices:
        factors[0] = factor
    bars = [Bar(p.day, p.high * f, p.low * f, p.close * f, int(p.volume / f))
            for p, f in zip(prices[start:], factors[start:], strict=True)]
    return bars, notes[::-1], last_event


def _fraction(value: Decimal) -> str:
    from fractions import Fraction

    return str(Fraction(value).limit_denominator(10))


def percent_change(now: Decimal, before: Decimal) -> Decimal:
    return 100 * (now - before) / before


def analyse(prices: list[Price], confirmed: dict[date, tuple[Decimal, str]] | None = None) -> StockAnalysis:
    """Describe the last year of prices, using only days that exist."""
    bars, notes, event = adjusted(prices, confirmed)
    if not bars:
        return StockAnalysis()
    last = bars[-1]
    result = StockAnalysis(notes=notes, last_event=event)
    for name, days in (("1 month", 30), ("3 months", 91), ("6 months", 182), ("1 year", ONE_YEAR)):
        target = last.day - timedelta(days=days)
        # The last trading day on or before the target, but not more than ten days earlier.
        before = [b for b in bars if target - timedelta(days=10) <= b.day <= target]
        result.returns[name] = percent_change(last.close, before[-1].close) if before else None
    year = [b for b in bars if b.day >= last.day - timedelta(days=ONE_YEAR + 7)]
    result.bars = year
    result.high, result.low = max(year, key=lambda b: b.high), min(year, key=lambda b: b.low)
    recent = [b.volume for b in bars if b.day > last.day - timedelta(days=91)]
    result.average_volume = sum(recent) // len(recent)
    if len(year) >= 30:
        steps = [(b.close / a.close).ln() for a, b in zip(year, year[1:], strict=False)]
        mean = sum(steps) / len(steps)
        variance = sum((s - mean) ** 2 for s in steps) / (len(steps) - 1)
        result.volatility = 100 * variance.sqrt() * Decimal(252).sqrt()
    peak = year[0]
    for bar in year:
        peak = bar if bar.close >= peak.close else peak
        fall = percent_change(bar.close, peak.close)
        if result.deepest_fall is None or fall < result.deepest_fall:
            result.deepest_fall, result.fall_from, result.fall_to = fall, peak.day, bar.day
    return result


def stored_prices(session, company_id: int) -> list[Price]:
    return list(session.scalars(select(Price).where(Price.company_id == company_id).order_by(Price.day)))
