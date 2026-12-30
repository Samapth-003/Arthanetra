"""Web API, downloads, comparison, exports, OCR and the interface."""

import csv
import io
import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal as D

import httpx
import pytest
from fastapi.testclient import TestClient

from arthanetra import events
from arthanetra.api import create_app
from arthanetra.config import PROJECT_ROOT
from arthanetra.db import india_now
from arthanetra.errors import BlockedSource, InvalidDocument
from arthanetra.export import view_csv, view_html
from arthanetra.fetch import check_url, download
from arthanetra.service import Arthanetra
from tests.conftest import add, make_settings
from tests.factory import BANK_INCOME, Report, Statement, as_scan, build, standard


@pytest.fixture
def client(library):
    with TestClient(create_app(service=library)) as c:
        yield c


def test_administration_needs_a_login(client):
    calls = [client.post("/admin/reports", data={"symbol": "INFY"}, files={"file": b"x"}),
             client.delete("/admin/reports/1"), client.get("/admin/review"),
             client.post("/admin/review/1", json={"action": "approve", "reason": "x"}),
             client.post("/admin/reports/1/release", json={"reason": "x"}),
             client.delete("/admin/reports/1", headers={"Authorization": "Bearer wrong"})]
    assert [c.status_code for c in calls] == [401] * len(calls)
    for _ in range(5):
        assert client.post("/admin/login", json={"password": "guess"}).status_code == 401
    assert "Too many" in client.post("/admin/login", json={"password": "test-password"}).json()["message"]


def test_api_round_trip(client):
    token = client.post("/admin/login", json={"password": "test-password"}).json()["token"]
    admin = {"Authorization": f"Bearer {token}"}
    pdf = build(standard("Wipro Limited"))
    made = client.post("/admin/reports", data={"symbol": "wipro"}, files={"file": ("w.pdf", pdf)}, headers=admin)
    assert made.status_code == 201 and made.json()["status"] == "ready"
    again = client.post("/admin/reports", data={"symbol": "WIPRO"}, files={"file": ("w.pdf", pdf)}, headers=admin)
    assert again.status_code == 409
    figures = client.get("/companies/WIPRO/figures").json()["metrics"]["revenue_from_operations"]
    assert figures[-1]["value"] == "1200" and figures[-1]["shown"] == "₹1,200 crore"
    answer = client.post("/ask", json={"symbol": "WIPRO", "question": "consolidated revenue growth FY2025"}).json()
    assert answer["calculation"]["result"].startswith("20")
    image = client.get(f"/evidence/fact/{figures[-1]['id']}.png")
    assert image.headers["content-type"] == "image/png"
    assert client.delete(f"/admin/reports/{made.json()['id']}", headers=admin).status_code == 204
    assert client.get("/companies/WIPRO/figures").json()["metrics"] == {}


# ---------------------------------------------------------------- downloads

@pytest.mark.parametrize("url", [
    "http://www.bseindia.com/a.pdf", "https://evil.example/a.pdf", "https://www.bseindia.com.evil.example/a.pdf",
    "https://user@www.bseindia.com/a.pdf", "https://127.0.0.1/a.pdf", "file:///etc/passwd",
    "https://www.bseindia.com:8443/a.pdf"])
def test_only_approved_sources(tmp_path, url):
    with pytest.raises(BlockedSource):
        check_url(url, make_settings(tmp_path))


def test_an_approved_name_on_a_private_address_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *a: [(2, 1, 6, "", ("10.0.0.5", 443))])
    with pytest.raises(BlockedSource, match="private"):
        check_url("https://www.bseindia.com/a.pdf", make_settings(tmp_path))


@pytest.mark.parametrize("answer,error", [
    (httpx.Response(302, headers={"location": "https://evil.example/x.pdf"}), BlockedSource),
    (httpx.Response(302, headers={"location": "/again"}), BlockedSource),
    (httpx.Response(403), BlockedSource), (httpx.Response(200, text="<html>"), InvalidDocument),
    (httpx.Response(200, content=b"%PDF-" + b"0" * 3_000_000), InvalidDocument)])
def test_downloads_are_checked(tmp_path, monkeypatch, answer, error):
    monkeypatch.setattr("socket.getaddrinfo", lambda *a: [(2, 1, 6, "", ("8.8.8.8", 443))])
    transport = httpx.MockTransport(lambda request: answer)
    with pytest.raises(error):
        download("https://www.bseindia.com/a.pdf", tmp_path / "x.pdf", make_settings(tmp_path, max_pdf_mb=1),
                 transport)


# ---------------------------------------------------------------- comparison and export

def test_compare_blocks_different_definitions(app):
    add(app, standard())
    add(app, Report("HDFC Bank Limited", [Statement("Consolidated Profit and Loss Account", BANK_INCOME)]),
        "HDFCBANK")
    companies, rows = app.compare(["INFY", "HDFCBANK"], 2025, "consolidated")
    assert [c.symbol for c in companies] == ["INFY", "HDFCBANK"]
    table = {r.metric_key: r.cells for r in rows}
    for key in ("revenue_from_operations", "total_income", "bank_total_income", "bank_net_profit"):
        assert all(c.value is None for c in table[key]) and all(c.reason for c in table[key]), key
    assert table["bank_net_profit"][0].reason.startswith("Infosys reports as a non-financial company")


def test_compare_like_for_like(library):
    _, rows = library.compare(["INFY", "TCS"], 2025, "consolidated")
    revenue = next(r for r in rows if r.metric_key == "revenue_from_operations")
    assert [c.value for c in revenue.cells] == [D(1200), D(1200)]
    assert {c.fact.company_id for c in revenue.cells} == {library.company("INFY").id, library.company("TCS").id}
    _, rows = library.compare(["INFY", "WIPRO"], 2025, "consolidated")
    assert rows[0].cells[1].value is None and "No validated" in rows[0].cells[1].reason
    for symbols in (["INFY"], ["INFY", "infy"], ["INFY", "TCS", "ITC", "BEL", "LT"]):
        with pytest.raises(InvalidDocument):
            library.compare(symbols, 2025, "consolidated")


def test_csv_and_summary(app):
    rows = [("Revenue from operations", "1,200", "1,000"), ("Other income", "(100)", "50"),
            ("Total income", "1,100", "1,050")]
    r = add(app, Report(statements=[Statement("Consolidated Statement of Profit and Loss", rows)]),
            source_url="=HYPERLINK(1)")
    view = app.company_view("INFY", "consolidated")
    table = list(csv.DictReader(io.StringIO(view_csv(view).removeprefix("\ufeff"))))
    cell = next(x for x in table if x["value"] == "-100")
    assert cell["unit"] == "INR crore" and cell["source"] == "'=HYPERLINK(1)" and cell["pdf_page"] == "2"
    page = view_html(view)
    for expected in ("₹1,200 crore", r.title, "SYNTHETIC TEST DATA", "not investment advice", "Printed on"):
        assert expected in page


def test_html_is_escaped(app):
    add(app, standard(), source_url="https://x/<script>alert(1)</script>")
    assert "<script>" not in view_html(app.company_view("INFY", "consolidated"))


# ---------------------------------------------------------------- OCR

class FakeOcr:
    """Returns the true words of the page, optionally with one damaged cell."""

    def __init__(self, pdf, replace=None, confidence=0.99):
        import pdfplumber
        self.pages = [[(w["text"], w["x0"], w["top"], w["x1"], w["bottom"]) for w in p.extract_words()]
                      for p in pdfplumber.open(io.BytesIO(pdf)).pages]
        self.replace, self.confidence, self.calls = replace or {}, confidence, 0

    def read(self, _image):
        page, scale = self.pages[self.calls], 150 / 72
        self.calls += 1
        return [(self.replace.get(t, t), self.confidence, (x0 * scale, y0 * scale, x1 * scale, y1 * scale))
                for t, x0, y0, x1, y1 in page]


@pytest.mark.parametrize("damage,confidence,trusted", [
    ({}, 0.99, True), ({"1,300": "1,800"}, 0.99, False), ({"1,200": "l,2OO"}, 0.99, False), ({}, 0.6, False)])
def test_scans_are_read_and_doubtful_cells_are_held_back(tmp_path, damage, confidence, trusted):
    pdf = build(standard(statements=standard().statements[:1]))
    engine = FakeOcr(pdf, damage, confidence)
    service = Arthanetra(make_settings(tmp_path, ocr_enabled=True), ocr_factory=lambda: engine)
    from arthanetra.service import ImportRequest
    report = service.import_bytes(as_scan(pdf), ImportRequest("INFY"))
    assert report.ocr_pages == 2
    facts = [f for f in service.report_facts(report.id) if f.fiscal_year == 2025 and f.metric_key == "total_income"]
    assert facts and facts[0].method == "ocr"
    assert (facts[0].review_status == "validated") is trusted
    service.close()


def test_scans_without_ocr_are_reported_not_ignored(app):
    from arthanetra.service import ImportRequest
    report = app.import_bytes(as_scan(build(standard())), ImportRequest("INFY"))
    assert report.status == "quarantined" and report.unread_pages == 5
    assert app.options("INFY")["scopes"] == []


# ---------------------------------------------------------------- interface

@pytest.mark.parametrize("page,expected", [
    ("home", "Infosys"), ("company", "Stock analysis"), ("ask", "Infosys"),
    ("events", "In 3 days")])
def test_every_page_opens(library, monkeypatch, page, expected):
    from streamlit.testing.v1 import AppTest

    from arthanetra.ui import shared
    monkeypatch.setattr(shared, "service", lambda: library)
    from arthanetra.ui import pages
    monkeypatch.setattr(pages, "service", lambda: library)
    today = india_now().date()
    with library.database.session() as session:
        events.store(session, [events.Found("INFY", events.RESULTS, today + timedelta(days=3), today, "https://a.test")])
    script = f"from arthanetra.ui import pages\npages.{page}()\n"
    result = AppTest.from_string(script, default_timeout=30).run()
    assert not result.exception, result.exception
    shown = " ".join(str(getattr(e, "value", "")) + " " + str(getattr(e, "label", "")) for e in result.main)
    shown += " ".join(str(d.value.to_dict()) for d in result.dataframe) + " ".join(
        str(o) for s in result.selectbox for o in s.options)
    assert expected in shown


def test_an_update_of_the_code_reaches_a_running_app(tmp_path):
    """The online app gets new files while it runs. It once mixed the new app.py with the old pages."""
    script = """if True:
        import sys
        from streamlit.testing.v1 import AppTest
        from arthanetra.ui import pages
        del pages.EVENTS  # what the old code did not have
        app = AppTest.from_file("arthanetra/ui/app.py", default_timeout=60).run()
        assert not app.exception, app.exception
        new = sys.modules["arthanetra.ui.pages"]
        assert new is not pages and new.EVENTS
        app.run()
        assert sys.modules["arthanetra.ui.pages"] is new and not app.exception
        print("reloaded once")
    """
    done = subprocess.run([sys.executable, "-c", script], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "ARTHANETRA_VAR_DIR": str(tmp_path), "ARTHANETRA_ADMIN_PASSWORD": "x"})
    assert "reloaded once" in done.stdout, done.stderr[-2000:]


def test_the_interface_answers_and_resets_with_the_company(library, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from arthanetra.ui import pages, shared
    monkeypatch.setattr(shared, "service", lambda: library)
    monkeypatch.setattr(pages, "service", lambda: library)
    app = AppTest.from_string("from arthanetra.ui import pages\npages.ask()\n", default_timeout=30).run()
    app.text_input[0].set_value("consolidated revenue in FY2025")
    next(b for b in app.button if b.label == "Ask").click().run()
    assert "₹1,200 crore" in " ".join(m.value for m in app.markdown)
    app.selectbox[0].set_value("TCS").run()
    assert app.session_state["chat"] == [] and "₹1,200" not in " ".join(m.value for m in app.markdown)


def test_secrets_and_data_are_ignored_by_git():
    ignored = (PROJECT_ROOT / ".gitignore").read_text().split()
    assert {".env", "var/", "*.pdf", "*.db"} <= set(ignored)
