"""Import rules, quarantine, corrections and deletion."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import text

from arthanetra.batch import ManifestRow, run_batch
from arthanetra.errors import BlockedSource, DuplicateReport, InvalidDocument
from arthanetra.extraction.model import PageText, Word
from arthanetra.extraction.verify import check_issuer
from arthanetra.service import Filters
from tests.conftest import NOTES, add
from tests.factory import INCOME, Report, Statement, build, standard


def value(service, symbol="INFY", metric="revenue_from_operations", year=2025, scope="consolidated"):
    return next((p for p in service.company_view(symbol, scope).rows.get(metric, []) if p.fiscal_year == year), None)


def test_import_records_everything(app):
    r = add(app, standard())
    assert (r.status, r.fiscal_year, r.period_end) == ("ready", 2025, date(2025, 3, 31))
    assert r.reporting_standard == "Ind AS" and r.is_synthetic and len(r.checksum) == 64
    point = value(app)
    assert point.fact.value == D(1200) and point.fact.page_index == 2


def test_same_file_twice_is_refused(app):
    add(app, standard())
    with pytest.raises(DuplicateReport):
        add(app, standard())
    assert app.counts()["reports"] == 1


def test_wrong_issuer_is_quarantined_and_unused(app):
    r = add(app, standard("Tata Consultancy Services Limited"), "INFY")
    assert r.status == "quarantined" and "Tata Consultancy Services" in r.status_note
    assert app.options("INFY")["scopes"] == []
    assert app.ask("INFY", "consolidated revenue in FY2025").kind == "not_verified"


def test_similar_bank_names_are_told_apart(app):
    assert add(app, standard("State Bank of India"), "SBIN").status != "quarantined"
    assert add(app, standard("Bank of India", cover="Annual accounts"), "BANKINDIA").status != "quarantined"
    assert add(app, standard("State Bank of India", cover="Other"), "BANKINDIA").status == "quarantined"


def page(index, line):
    return PageText(index, 600, 800, [Word(w, i * 60, i * 60 + 50, 100, 112) for i, w in enumerate(line.split())])


def test_a_hindi_edition_in_front_does_not_hide_the_name():
    pages = [page(i, "यूनियन बैंक ऑफ इंडिया वार्षिक रिपोर्ट 2026") for i in range(1, 21)]
    pages.append(page(21, "Union Bank of India annual report 2026"))
    names = [("UNIONBANK", "Union Bank of India"), ("INFY", "Infosys Limited")]
    assert check_issuer(pages, "UNIONBANK", names).confirmed


def test_a_subsidiary_may_name_its_parent_more_often():  # HDFC Life
    names = [("HDFCLIFE", "HDFC Life Insurance Company"), ("HDFCBANK", "HDFC Bank")]
    own = [page(1, "HDFC Life Insurance Company annual report")] + [
        page(i, "HDFC Life Insurance Company sells through HDFC Bank and HDFC Bank branches" if i > 20
             else "HDFC Life Insurance Company and HDFC Bank") for i in range(2, 30)]
    assert check_issuer(own, "HDFCLIFE", names).confirmed
    parents = [page(1, "HDFC Bank annual report")] + [page(i, "HDFC Bank and its group") for i in range(2, 30)]
    parents.append(page(30, "HDFC Life Insurance Company is a subsidiary of HDFC Bank"))
    assert not check_issuer(parents, "HDFCLIFE", names).confirmed


def test_wrong_year_is_quarantined(app):
    r = add(app, standard(), fiscal_year=2023)
    assert r.status == "quarantined" and "FY2024–25, not FY2022–23" in r.status_note


def test_second_report_for_a_period_needs_a_decision(app):
    first = add(app, standard())
    rows = [("Revenue from operations", "1,250", "1,000"), ("Other income", "50", "50"),
            ("Total income", "1,300", "1,050")]
    changed = Report(statements=[Statement("Consolidated Statement of Profit and Loss", rows)])
    second = add(app, changed)
    assert second.status == "quarantined" and value(app).fact.value == D(1200)
    with pytest.raises(InvalidDocument):
        app.release_report(second.id, "looks fine")
    app.release_report(second.id, "Company published a corrected edition", corrected_edition=True)
    assert value(app).fact.value == D(1250)
    assert app.report(first.id).superseded and app.counts()["reports"] == 2  # the original is kept
    app.delete_report(second.id)
    assert value(app).fact.value == D(1200)  # the original is used again


def test_restated_figures_keep_both_versions(app):
    add(app, standard())
    later = [("Revenue from operations", "1,500", "1,190"), ("Other income", "100", "110"),
             ("Total income", "1,600", "1,300")]
    add(app, Report(cover="Annual Report 2025-26", statements=[Statement(
        "Consolidated Statement of Profit and Loss", later, columns=("March 31, 2026", "March 31, 2025"))]))
    point = value(app)
    assert point.fact.value == D(1200) and [o.value for o in point.others] == [D(1190)]
    assert point.others[0].restated
    result = app.ask("INFY", "What was consolidated revenue in FY2025?")
    assert "1,200" in result.text and any("1,190" in n for n in result.notes) and len(result.citations) == 2


def test_review_queue_and_history(app):
    rows = [("Revenue from operations", "1,200", "1,000"), ("Other income", "100", "50"),
            ("Total income", "1,900", "1,050")]
    r = add(app, Report(statements=[Statement("Consolidated Statement of Profit and Loss", rows)]))
    assert r.status == "needs_review" and value(app) is None
    queue = {f.metric_key: f for f in app.review_queue("INFY")}
    assert set(queue) == {"revenue_from_operations", "other_income", "total_income"}
    with pytest.raises(InvalidDocument):
        app.review(queue["total_income"].id, "approve", "  ")
    fixed = app.review(queue["total_income"].id, "correct", "Misprint: page shows 1,300", printed_value=D(1300))
    assert fixed.value == D(1300) and fixed.review_status == "corrected"
    history = app.history(fixed.id)
    assert (history[0].old_value, history[0].new_value) == (D(1900), D(1300)) and "Misprint" in history[0].reason
    app.review(queue["revenue_from_operations"].id, "approve", "Checked on the page")
    app.review(queue["other_income"].id, "reject", "Not needed")
    assert app.review_queue("INFY") == [] and app.report(r.id).status == "ready"
    assert value(app).fact.value == D(1200) and value(app, metric="other_income") is None


def test_a_unit_correction_recalculates(app):
    add(app, Report(statements=[Statement("Consolidated Statement of Profit and Loss", INCOME, "")]))
    fact = next(f for f in app.review_queue("INFY") if f.metric_key == "revenue_from_operations"
                and f.fiscal_year == 2025)
    with pytest.raises(InvalidDocument, match="unit"):
        app.review(fact.id, "approve", "ok")
    assert app.review(fact.id, "correct", "The page says lakh", unit="lakh").value == D(12)


def test_delete_removes_every_trace(library):
    report = library.reports("TCS")[0]
    question = "What was the zebra project in Nagpur?"
    assert library.ask("TCS", question).kind == "excerpt"
    pdf = library.settings.pdf_dir / f"{report.checksum}.pdf"
    assert pdf.exists()
    with library.database.session() as s:
        s.execute(text("INSERT INTO embeddings SELECT id, 'm', x'00' FROM passages WHERE report_id = :r"),
                  {"r": report.id})
        s.execute(text("INSERT INTO answer_cache (company_id, cache_key, answer_json) VALUES (:c, 'k', '{}')"),
                  {"c": report.company_id})
    library.delete_report(report.id)
    assert not pdf.exists()
    with library.database.session() as s:
        for table in ("facts", "passages"):
            assert s.execute(text(f"SELECT count(*) FROM {table} WHERE report_id = :r"),  # noqa: S608
                             {"r": report.id}).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM embeddings")).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM answer_cache")).scalar() == 0
        assert s.execute(text("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'zebra'")).scalar() == 0
    assert library.ask("TCS", question).kind == "not_verified"
    assert library.ask("INFY", "consolidated revenue in FY2025").kind == "figure"  # others are untouched


def test_reread_replaces_figures_but_keeps_corrected_reports(app):
    first = add(app, standard())
    second = add(app, standard("Tata Consultancy Services Limited"), symbol="TCS")
    with app.database.session() as session:
        session.execute(text("UPDATE facts SET value = '1' WHERE report_id = :r"), {"r": first.id})  # badly read
    fact = next(f for f in app.report_facts(second.id) if f.value is not None)
    app.review(fact.id, "correct", "Checked on the page", printed_value=fact.raw_value)
    results = [text for _, text in app.reread()]
    assert results[0].startswith("ready") and "corrections" in results[1]
    fresh = app.reports("INFY")[0]
    assert D(1200) in {f.value for f in app.report_facts(fresh.id)}
    assert (app.settings.pdf_dir / f"{fresh.checksum}.pdf").exists() and app.reports("TCS")[0].id == second.id


def test_reread_keeps_a_corrected_edition_in_place_of_the_first(app):
    add(app, standard())
    newer = add(app, standard(notes=NOTES), corrected_edition=True)
    assert newer.supersedes_id
    assert [text.split(".")[0] for _, text in app.reread()] == ["ready", "ready"]
    first, second = sorted(app.reports("INFY"), key=lambda r: r.id)
    assert first.superseded and second.supersedes_id == first.id and not second.superseded
    assert not list((app.settings.var_dir / "reread").iterdir())


def test_batch_records_each_result_and_resumes(app):
    good, wrong = build(standard()), build(standard("Tata Consultancy Services Limited"))
    calls = []

    def fetch(url, target, _settings):
        calls.append(url)
        if url.endswith("blocked"):
            raise BlockedSource("The site refused.")
        target.write_bytes({"good": good, "same": good, "wrong": wrong}[url.rsplit("/", 1)[1]])

    rows = [ManifestRow("INFY", "annual_report", date(2025, 3, 31), f"https://x/{n}", None, False, True, "")
            for n in ("good", "same", "wrong", "blocked")]
    results = [i.status for i in run_batch(app.importer, app.database, rows, fetch=fetch)]
    assert results == ["imported", "duplicate", "quarantined", "failed"]
    calls.clear()
    list(run_batch(app.importer, app.database, rows, fetch=fetch))
    assert calls == ["https://x/blocked"]  # only the failure is tried again
    calls.clear()
    list(run_batch(app.importer, app.database, rows, retry=True, fetch=fetch))
    assert "https://x/good" not in calls and "https://x/wrong" in calls  # a stored report is left alone


def test_the_manifest_uses_known_companies_and_hosts(app):
    from arthanetra.batch import read_manifest
    from arthanetra.fetch import urlsplit
    rows = read_manifest(app.settings.seed_dir / "source_manifest.csv")
    assert rows and len({r.url for r in rows}) == len(rows)
    for row in rows:
        app.company(row.symbol)
        assert urlsplit(row.url).hostname in app.settings.host_allowlist


def test_filters_never_reach_into_another_report(library):
    tcs = library.reports("TCS")[0]
    result = library.ask("INFY", "What does the report say about liquidity risk?", Filters(report_ids=[tcs.id]))
    assert result.kind == "not_verified"
    assert NOTES[0][1][:30] in library.ask("INFY", "What does the report say about liquidity risk?").text
