"""Measure accuracy against answers that were read from the PDFs by hand.

Usage: python scripts/evaluate.py [--out eval/results.json]
Needs the reports in data/source_manifest.csv to be imported first. A test whose
report is not stored is counted as pending, never as passed.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from arthanetra.catalogue import get_company  # noqa: E402
from arthanetra.db import Report  # noqa: E402
from arthanetra.qa import NOT_VERIFIED, Filters, retrieve  # noqa: E402
from arthanetra.records import series, trusted_facts  # noqa: E402
from arthanetra.service import Arthanetra  # noqa: E402


def rows(name: str) -> list[dict]:
    with open(ROOT / "eval" / name, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def has_report(service, symbol: str) -> bool:
    return any(r.status in ("ready", "needs_review") for r in service.reports(symbol))


def check_cells(service) -> list[dict]:
    results = []
    for row in rows("cells.csv"):
        outcome = {**row, "result": "pending", "found": None}
        if has_report(service, row["symbol"]):
            with service.database.session() as session:
                facts = trusted_facts(session, get_company(session, row["symbol"]))
            points = [p for p in series(facts, row["metric"], row["scope"], int(row["months"]))
                      if p.fiscal_year == int(row["fiscal_year"])]
            # For a quarter, the last one in the year; for a balance, the year end.
            point = points[-1] if points else None
            everything = [point.fact, *point.others] if point else []
            match = [f for f in everything if f.value == Decimal(row["expected"])]
            outcome["found"] = str(point.fact.value) if point else None
            outcome["result"] = "correct" if match else "wrong"
        results.append(outcome)
    return results


def check_retrieval(service, mode: str) -> list[dict]:
    results = []
    for row in rows("questions.csv"):
        if row["kind"] != "narrative":
            continue
        outcome = {"id": row["id"], "split": row["split"], "result": "pending", "pages": []}
        if has_report(service, row["symbol"]):
            with service.database.session() as session:
                company = get_company(session, row["symbol"])
                hits, _ = retrieve(session, company, row["question"], Filters(None, int(row["fiscal_year"])),
                                   service.embedder, mode, limit=3)
                annual = {r.id for r in session.scalars(select(Report).where(
                    Report.company_id == company.id, Report.filing_type == "annual_report"))}
                pages = [h.passage.page_index for h in hits if h.passage.report_id in annual]
            wanted = {int(p) for p in row["pages"].split("|")}
            outcome["pages"] = pages
            outcome["result"] = "found" if wanted & set(pages) else "missed"
        results.append(outcome)
    return results


def check_answers(service) -> list[dict]:
    results = []
    for row in rows("questions.csv"):
        outcome = {"id": row["id"], "kind": row["kind"], "split": row["split"], "question": row["question"],
                   "result": "pending"}
        if has_report(service, row["symbol"]):
            started = time.perf_counter()
            filters = Filters(None, int(row["fiscal_year"]) if row["fiscal_year"] else None)
            answer = service.ask(row["symbol"], row["question"], filters)
            outcome.update(seconds=round(time.perf_counter() - started, 2), answer=answer.text, method=answer.method,
                           pages=[c.page_index for c in answer.citations])
            if row["kind"] == "unsupported":
                good = answer.text.startswith(NOT_VERIFIED) and not answer.citations
            else:
                wanted = {int(p) for p in row["pages"].split("|")}
                good = row["must_contain"] in answer.text and bool(wanted & set(outcome["pages"]))
            outcome["result"] = "correct" if good else "wrong"
        results.append(outcome)
    return results


def score(results: list[dict], good: str) -> str:
    run = [r for r in results if r["result"] != "pending"]
    waiting = len(results) - len(run)
    return f"{sum(r['result'] == good for r in run)}/{len(run)}" + (f" ({waiting} pending)" if waiting else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "eval" / "results.json"))
    args = parser.parse_args()
    service = Arthanetra()
    cells = check_cells(service)
    retrieval = {mode: check_retrieval(service, mode) for mode in ("keyword", "semantic", "hybrid")}
    answers = check_answers(service)
    supported = [a for a in answers if a["kind"] != "unsupported"]
    unsupported = [a for a in answers if a["kind"] == "unsupported"]
    summary = {}
    # The brief's targets cover Infosys, TCS, two banks and Wipro. "unseen-2" is a later, separate test.
    for split in ("brief", "development", "unseen", "unseen-2"):
        def part(items, wanted=split):
            return [i for i in items if i["split"] == wanted
                    or (wanted == "brief" and i["split"] in ("development", "unseen"))]
        summary[split] = {
            "financial cells": score(part(cells), "correct"),
            **{f"evidence in top 3, {m}": score(part(r), "found") for m, r in retrieval.items()},
            "supported answers": score(part(supported), "correct"),
            "abstentions": score(part(unsupported), "correct")}
    for split, scores in summary.items():
        print(f"\n{split}")
        for name, result in scores.items():
            print(f"  {name:32} {result}")
    print("\nFailures")
    for item in [*cells, *(r for m in retrieval.values() for r in m), *answers]:
        if item["result"] in ("wrong", "missed"):
            print(" ", {k: (v[:200] if isinstance(v, str) else v) for k, v in item.items()})
    Path(args.out).write_text(json.dumps({"summary": summary, "cells": cells, "retrieval": retrieval,
                                          "answers": answers}, ensure_ascii=False, indent=1), encoding="utf-8")
    service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
