import csv
import hashlib

import pytest
from fastapi.testclient import TestClient

from arthanetra.api import create_app
from arthanetra.catalogue import read_catalogue
from arthanetra.config import PROJECT_ROOT
from arthanetra.errors import UnknownCompany

# Checksum of the CSV block in the original project brief.
BRIEF_SHA256 = "65feee8650d1feeb570030a4f9ebde9f2de59f94c13f56c4c3d96fe28a2e30b0"


def rows():
    with open(PROJECT_ROOT / "data" / "companies.csv", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_catalogue_is_exactly_the_brief():
    data = (PROJECT_ROOT / "data" / "companies.csv").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == BRIEF_SHA256
    assert len(rows()) == 91
    assert len({r["symbol"] for r in rows()}) == 91
    assert len(read_catalogue(PROJECT_ROOT / "data")) == 91


@pytest.mark.parametrize("symbol,name", [
    ("M&M", "Mahindra & Mahindra"), ("LTF", "L&T Finance"), ("NESTLEIND", "Nestlé India"),
    ("BAJAJ-AUTO", "Bajaj Auto"), ("TMPV", "Tata Motors Passenger Vehicles"), ("BSE", "BSE")])
def test_names_and_punctuation(app, symbol, name):
    assert app.company(symbol).name == name
    assert app.company(symbol.lower()).symbol == symbol


def test_database_holds_all_companies_with_stable_ids(app):
    before = {c.symbol: c.id for c in app.companies()}
    from arthanetra.catalogue import seed_companies
    with app.database.session() as session:
        assert seed_companies(session, app.settings.seed_dir) == 0
    assert {c.symbol: c.id for c in app.companies()} == before
    assert set(before) == {r["symbol"] for r in rows()}


@pytest.mark.parametrize("bad", ["ZOMATO", "", "INFY' OR '1'='1", "%", "M&", "INFY;DROP TABLE companies"])
def test_unknown_symbols_are_rejected(app, bad):
    with pytest.raises(UnknownCompany):
        app.company(bad)
    assert len(app.companies()) == 91


def test_search_ignores_case_and_accents_and_wildcards(app):
    assert [c.symbol for c in app.companies("nestle")] == ["NESTLEIND"]
    assert [c.symbol for c in app.companies("infOSys")] == ["INFY"]
    assert {c.symbol for c in app.companies("m&m")} == {"M&M"}
    assert app.companies("%") == [] and app.companies("_") == []


def test_every_endpoint_enforces_the_allowlist(library):
    with TestClient(create_app(service=library)) as client:
        token = client.post("/admin/login", json={"password": "test-password"}).json()["token"]
        admin = {"Authorization": f"Bearer {token}"}
        calls = [
            client.get("/companies/ZOMATO"), client.get("/companies/ZOMATO/figures"),
            client.get("/companies/ZOMATO/export.csv"), client.get("/companies/ZOMATO/summary.html"),
            client.get("/compare", params={"symbols": ["INFY", "ZOMATO"], "fiscal_year": 2025}),
            client.get("/reports", params={"symbol": "ZOMATO"}),
            client.post("/ask", json={"symbol": "ZOMATO", "question": "What was revenue?"}),
            client.post("/admin/reports", data={"symbol": "ZOMATO"}, files={"file": ("a.pdf", b"%PDF-1.4")},
                        headers=admin),
            client.post("/admin/reports/from-url", headers=admin, json={
                "symbol": "ZOMATO", "url": "https://www.bseindia.com/a.pdf"}),
            client.get("/admin/review", params={"symbol": "ZOMATO"}, headers=admin),
        ]
        assert [c.status_code for c in calls] == [404] * len(calls)
        assert client.get("/companies/M%26M").json()["symbol"] == "M&M"
        assert client.get("/evidence/fact/99999.png").status_code == 404


def test_there_is_no_way_to_add_a_company(library):
    routes = [(r.path, r.methods) for r in create_app(service=library).routes]
    assert not [p for p, m in routes if p.startswith("/companies") and m - {"GET", "HEAD"}]
    assert not [p for p, _ in routes if p.startswith("/admin/compan")]


def test_coverage_counts_real_reports_only(library):
    rows_ = library.coverage()
    assert len(rows_) == 91
    # The stored reports are synthetic, so they must not count as coverage.
    assert all(not r.annual_years and r.status == "No reports" for r in rows_)


# Which statement format a listed industry must use. Every other industry reports as "industrial".
FORMATS = {"Private Sector Bank": "bank", "Public Sector Bank": "bank", "Other Bank": "bank",
           "Life Insurance": "insurer", "Non Banking Financial Company (NBFC)": "nbfc", "Holding Company": "nbfc", "Investment Company": "nbfc",
           "Stockbroking & Allied": "nbfc"}


def test_company_types_agree_with_the_listed_industry():
    with open(PROJECT_ROOT / "data" / "company_profiles.csv", encoding="utf-8", newline="") as handle:
        profiles = list(csv.DictReader(handle))
    assert all(r["checked_in"] for r in profiles)
    for row in profiles:
        if row["industry"]:
            assert row["profile"] == FORMATS.get(row["industry"], "industrial"), row


def test_every_company_has_an_annual_report_to_download():
    from arthanetra.batch import read_manifest
    from arthanetra.config import Settings
    manifest = read_manifest(PROJECT_ROOT / "data" / "source_manifest.csv")
    assert {r.symbol for r in manifest} == {r["symbol"] for r in rows()}
    assert len({r.url for r in manifest}) == len(manifest)
    hosts = Settings(_env_file=None).approved_hosts
    assert {r.url.split("/")[2] for r in manifest if r.automatic} <= set(hosts.split(","))
