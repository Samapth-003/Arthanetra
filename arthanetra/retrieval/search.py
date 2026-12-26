"""Passage search. Every query is limited to one company before ranking."""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import Embedding, Passage, Report

USABLE_REPORTS = ("ready", "needs_review")

STOPWORDS = set(
    "a an and are as at be been by can could did do does for from had has have how i in into is it its "
    "may me more most of on or our over please say says said show tell than that the their them there these "
    "they this to under was we were what when where which who whom whose why will with would you your about "
    "any all also describe explain give list much many main major key company companys report reported reports "
    "during according mention mentioned discuss discussed year fy annual".split())


@dataclass
class Hit:
    passage: Passage
    score: float
    source: str  # keyword | semantic | both


def content_terms(question: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9-]+|\d[\d,.]*\d", question.lower())
    return [w for w in dict.fromkeys(words) if w not in STOPWORDS and len(w) > 1]


def fts_query(terms: list[str]) -> str:
    """Quote each word, so punctuation can never act as search syntax."""
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


def allowed_reports(session: Session, company_id: int, report_ids: list[int] | None) -> list[int]:
    statement = select(Report.id).where(
        Report.company_id == company_id, Report.status.in_(USABLE_REPORTS),
        Report.superseded.is_(False))
    if report_ids is not None:
        statement = statement.where(Report.id.in_(report_ids))
    return list(session.scalars(statement))


def keyword_search(session: Session, company_id: int, question: str, reports: list[int],
                   scope: str | None = None, limit: int = 20) -> list[Hit]:
    terms = content_terms(question)
    if not terms or not reports:
        return []
    marks = ", ".join(f":r{i}" for i in range(len(reports)))
    scope_sql = "AND p.scope IN (:scope, 'unknown')" if scope else ""
    rows = session.execute(text(
        f"""SELECT p.id, bm25(passages_fts, 3.0, 1.0) AS rank
            FROM passages_fts JOIN passages p ON p.id = passages_fts.rowid
            WHERE passages_fts MATCH :query AND p.company_id = :company
              AND p.report_id IN ({marks}) {scope_sql}
            ORDER BY rank LIMIT :limit"""),  # noqa: S608 (only parameter names are inserted)
        {"query": fts_query(terms), "company": company_id, "limit": limit,
         **({"scope": scope} if scope else {}), **{f"r{i}": r for i, r in enumerate(reports)}},
    ).all()
    passages = {p.id: p for p in session.scalars(
        select(Passage).where(Passage.id.in_([r.id for r in rows])))}
    return [Hit(passages[r.id], -r.rank, "keyword") for r in rows]


def semantic_search(session: Session, embedder, company_id: int, question: str,
                    reports: list[int], scope: str | None = None, limit: int = 20) -> list[Hit]:
    import numpy

    from .embed import nearest

    statement = (select(Passage, Embedding.vector)
                 .join(Embedding, Embedding.passage_id == Passage.id)
                 .where(Passage.company_id == company_id, Passage.report_id.in_(reports),
                        Embedding.model == embedder.name))
    if scope:
        statement = statement.where(Passage.scope.in_([scope, "unknown"]))
    rows = session.execute(statement).all()
    if not rows:
        return []
    matrix = numpy.frombuffer(b"".join(r.vector for r in rows), dtype="float32").reshape(len(rows), -1)
    return [Hit(rows[i].Passage, score, "semantic")
            for i, score in nearest(matrix.copy(), embedder.encode([question])[0], limit)]


def combine(keyword: list[Hit], semantic: list[Hit], limit: int) -> list[Hit]:
    """Reciprocal rank fusion: a passage ranked well by both methods rises."""
    scores: dict[int, float] = {}
    hits: dict[int, Hit] = {}
    for results in (keyword, semantic):
        for rank, hit in enumerate(results):
            key = hit.passage.id
            scores[key] = scores.get(key, 0.0) + 1.0 / (30 + rank)
            source = "both" if key in hits else hit.source
            hits[key] = Hit(hit.passage, scores[key], source)
    return sorted(hits.values(), key=lambda h: -h.score)[:limit]
