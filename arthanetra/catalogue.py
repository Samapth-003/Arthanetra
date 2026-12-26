"""The fixed list of companies. This module is the server-side allowlist."""

from __future__ import annotations

import csv
import unicodedata
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Company
from .errors import UnknownCompany

EXPECTED_COUNT = 91
PROFILES = {"industrial", "bank", "nbfc", "insurer"}


def read_catalogue(seed_dir: Path) -> list[dict[str, str]]:
    with open(seed_dir / "companies.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    with open(seed_dir / "company_profiles.csv", encoding="utf-8", newline="") as handle:
        profiles = {r["symbol"]: r["profile"] for r in csv.DictReader(handle)}
    symbols = [r["symbol"] for r in rows]
    if len(symbols) != EXPECTED_COUNT or len(set(symbols)) != EXPECTED_COUNT:
        raise ValueError(f"The catalogue must hold {EXPECTED_COUNT} unique symbols")
    if set(profiles) != set(symbols) or not set(profiles.values()) <= PROFILES:
        raise ValueError("company_profiles.csv does not match companies.csv")
    return [{**r, "profile": profiles[r["symbol"]]} for r in rows]


def seed_companies(session: Session, seed_dir: Path) -> int:
    """Insert missing companies. IDs never change once given."""
    existing = {c.symbol: c for c in session.scalars(select(Company))}
    added = 0
    for row in read_catalogue(seed_dir):
        company = existing.get(row["symbol"])
        if company is None:
            session.add(Company(symbol=row["symbol"], name=row["company_name"],
                                profile=row["profile"]))
            added += 1
        else:
            company.name, company.profile = row["company_name"], row["profile"]
    return added


def get_company(session: Session, symbol: str) -> Company:
    """Look up one symbol, ignoring case. Anything else is rejected."""
    company = session.scalar(select(Company).where(Company.symbol == str(symbol).strip().upper()))
    if company is None:
        raise UnknownCompany(f"{str(symbol)[:40]!r} is not in the ARTHANETRA catalogue.")
    return company


def _fold(text: str) -> str:
    """Lower case without accents, so "nestle" finds "Nestlé India"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def search_companies(session: Session, query: str = "") -> list[Company]:
    needle = _fold(query.strip())
    companies = session.scalars(select(Company).order_by(Company.name))
    return [c for c in companies if needle in _fold(c.name) or needle in _fold(c.symbol)]
