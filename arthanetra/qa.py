"""Question answering.

Numeric questions are answered from validated records with Python arithmetic.
Other questions are answered with quoted passages. If the evidence is weak,
the answer is NOT_VERIFIED.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .calculations import Calculation, growth
from .catalogue import _fold
from .db import AnswerCache, Company, Fact, Passage, Report
from .errors import NotAvailable
from .extraction.verify import _legal_forms, _plain
from .ingest import fy_label
from .metrics import BY_KEY, find_metric, metric_label
from .numbers import format_value, parse_number
from .records import Point, calculate, metric_months, period_label, series, trusted_facts
from .retrieval.search import (
    STOPWORDS,
    Hit,
    allowed_reports,
    combine,
    content_terms,
    fts_query,
    keyword_search,
    semantic_search,
)

NOT_VERIFIED = "I couldn't verify this in the selected reports."


@dataclass
class Citation:
    kind: str  # fact | passage
    id: int
    report_id: int
    report_title: str
    page_index: int
    printed_page: str | None
    excerpt: str
    label: str = ""

    @property
    def place(self) -> str:
        printed = f" (printed page {self.printed_page})" if self.printed_page else ""
        return f"{self.report_title}, PDF page {self.page_index}{printed}"


@dataclass
class Answer:
    kind: str  # figure | excerpt | clarify | not_verified | out_of_scope
    text: str
    citations: list[Citation] = field(default_factory=list)
    calculation: Calculation | None = None
    options: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    method: str = "Validated figures"

    def as_dict(self) -> dict:
        data = asdict(self)
        if self.calculation and self.calculation.result is not None:
            data["calculation"]["result"] = format(self.calculation.result, "f")
        return data


@dataclass
class Filters:
    scope: str | None = None  # consolidated | standalone
    fiscal_year: int | None = None
    report_ids: list[int] | None = None
    latest: bool = False  # take the latest period when the question names none, instead of asking


# ---------------------------------------------------------------- reading the question

_ADVICE = re.compile(
    r"\b(?:should|shall|can) (?:i|we|one) (?:buy|sell|invest|hold)|\b(?:buy|sell|hold) (?:or|recommendation)"
    r"|\btarget price|price target|(?:share|stock) price|\bpredict|\bforecast (?:the|its|next)|good investment"
    r"|worth (?:buying|investing)|\bmultibagger|\bintraday|\bwill .{0,40}(?:stock|share price|shares)\b"
    r"|\bis .{0,30} (?:undervalued|overvalued)", re.I)
_YEAR = re.compile(
    r"(?:\bFY\s?'?|\bfiscal(?: year)? )?(?<!\d)(20\d\d|(?<=FY)\d\d|(?<=FY )\d\d)\s?[-–/]\s?(\d{2}|20\d\d)\b"
    r"|\b(?:FY|fiscal(?: year)? )\s?'?(20\d\d|\d\d)\b|\b(20[0-3]\d)\b", re.I)
_CHANGE = re.compile(r"\b(?:growth|grow|grew|grown|change[ds]?|increase[ds]?|decrease[ds]?|yoy|year[- ]on[- ]year"
                     r"|year[- ]over[- ]year|rise|rose|fell|fall|decline[ds]?|compare[ds]?"
                     r"|difference|versus|vs)\b", re.I)
_EXPLAIN = re.compile(r"\b(?:why|reasons?|explain|explained|driven|drivers?|because|due to|how did management"
                      r"|management say|policy|policies|risks?|describe|strategy|comment|note on)\b", re.I)
_CAUSE = re.compile(r"\b(?:why|reasons?|cause[ds]?|drivers?|drove|driven)\b", re.I)
_BECAUSE = re.compile(r"because|due to|driven by|owing to|on account of|primarily|mainly|as a result|led by|attribut|"
                      r"resulted? (?:in|from)|reflect", re.I)
_MONTH_YEAR = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},?\s+)?(20\d\d)\b", re.I)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_LATEST = re.compile(r"\b(?:latest|most recent|last year|this year|current year)\b", re.I)
_QUARTER = re.compile(r"\bQ([1-4])\b|\b(first|second|third|fourth) quarter\b", re.I)


def years_in(question: str) -> list[int]:
    """Fiscal years named in a question, as the year each one ends."""
    years = []
    question = _MONTH_YEAR.sub(" ", question)  # "December 2024" is a date, not FY2024
    for match in _YEAR.finditer(question):
        start, end, short, single = match.groups()
        if start:
            start = start if len(start) == 4 else "20" + start
            year = int(end) if len(end) == 4 else int(start[:2] + end)
            if year != int(start) + 1:
                continue
        else:
            digits = short or single
            year = int(digits) if len(digits) == 4 else 2000 + int(digits)
        if year not in years:
            years.append(year)
    return years


def scope_named(question: str) -> str | None:
    q = question.lower()
    found = [s for s in ("consolidated", "standalone") if s in q]
    return found[0] if len(found) == 1 else None


def other_company(question: str, selected: Company, companies: list[Company]) -> Company | None:
    """A catalogue company named in the question that is not the selected one."""
    folded = f" {_plain(question)} "
    mine = _plain(selected.name)
    for company in sorted(companies, key=lambda c: -len(c.name)):
        if company.id == selected.id:
            continue
        name = _plain(re.sub(r"\(.*?\)", " ", company.name))
        if name in mine or not name:
            continue
        if " " in name:
            named = f" {name} " in folded
        else:  # one word: must be written as a name, with a capital letter
            named = bool(re.search(rf"\b{re.escape(company.name.split()[0])}\b", question)) or any(
                f" {form} " in folded for form in _legal_forms(company.name))
        if not named and re.fullmatch(r"[A-Z&-]{3,}", company.symbol):
            named = bool(re.search(rf"(?<![\w&-]){re.escape(company.symbol)}(?![\w&-])", question))
        if named and company.symbol not in selected.symbol:
            return company
    return None


# ---------------------------------------------------------------- numeric answers


def fact_citation(fact: Fact) -> Citation:
    return Citation("fact", fact.id, fact.report_id, fact.report.title, fact.page_index,
                    fact.printed_page, f"{fact.row_label}: {fact.raw_text}", fact.heading)


def _clarify(text_: str, options: list[str]) -> Answer:
    return Answer("clarify", text_, options=options, method="Clarification")


def _abstain(*notes: str) -> Answer:
    return Answer("not_verified", NOT_VERIFIED, notes=[n for n in notes if n], method="No evidence")


_FALLBACK = {"bank_net_interest_income": "bank_nii_calculated",
             "total_liabilities": "total_liabilities_calculated",
             "bank_net_profit": "bank_net_profit_group"}


def answer_number(session: Session, company: Company, question: str, metric: str,
                  filters: Filters) -> Answer:
    facts = trusted_facts(session, company)
    if filters.report_ids is not None:
        facts = [f for f in facts if f.report_id in filters.report_ids]
    if not facts:
        return _abstain(f"No validated figures for {company.name} are stored yet.")

    quarter = _QUARTER.search(question)
    months = 3 if quarter or re.search(r"\bquarter(?:ly)?\b", question, re.I) else 12
    parts = {"net_margin": "revenue_from_operations", "total_liabilities_calculated":
             "total_current_liabilities", "total_borrowings_calculated": "borrowings_current",
             "bank_nii_calculated": "bank_interest_earned"}
    present = {f.metric_key for f in facts}
    if metric not in present and metric not in parts and metric in _FALLBACK:
        metric = _FALLBACK[metric]
    base = parts.get(metric, metric)
    length = metric_months(base, months)
    rows = [f for f in facts if f.metric_key == base and f.months == length and f.value is not None]
    if not rows:
        waiting = session.scalar(select(Fact.id).where(
            Fact.company_id == company.id, Fact.metric_key == base,
            Fact.review_status == "needs_review").limit(1))
        return _abstain(f"No validated {metric_label(metric).lower()} figure was found.",
                        "A figure exists but is waiting for review." if waiting else "")

    # Scope
    scopes = sorted({f.scope for f in rows})
    scope = scope_named(question) or filters.scope
    notes = []
    if scope is None:
        if len(scopes) > 1:
            return _clarify("Do you want consolidated figures (the whole group) or standalone figures "
                            "(the parent company only)?", ["Consolidated", "Standalone"])
        scope = scopes[0]
        notes.append(f"Only {scope} figures are available, so those are used.")
    points = series(facts, base, scope, length)
    if not points:
        return _abstain(f"Only {scopes[0]} figures are available for this item.")

    # Period
    named = years_in(question)
    wanted = [y for y in named]
    if quarter and length == 3:
        number = int(quarter[1]) if quarter[1] else ["first", "second", "third", "fourth"].index(
            quarter[2].lower()) + 1
        points = [p for p in points if p.period_end.month == {1: 6, 2: 9, 3: 12, 4: 3}[number]]
    dates = {(int(y), _MONTHS.index(m.lower()) + 1) for m, y in _MONTH_YEAR.findall(question)}
    if dates:
        points = [p for p in points if (p.period_end.year, p.period_end.month) in dates]
        if not points:
            return _abstain(f"No validated {scope} {metric_label(metric).lower()} was found for that date.")
        wanted = [y for y in dict.fromkeys(p.fiscal_year for p in points)]
    if not wanted and filters.fiscal_year:
        wanted = [filters.fiscal_year]
    latest = filters.latest or bool(_LATEST.search(question))
    if not wanted and latest and points:
        wanted = [points[-1].fiscal_year]
    if base != metric:
        kept = [p for p in points
                if (c := calculate(facts, metric, scope, months, p.period_end)) and c.result is not None]
        points = kept or points
    by_year: dict[int, list[Point]] = {}
    for point in points:
        by_year.setdefault(point.fiscal_year, []).append(point)
    changing = bool(_CHANGE.search(question)) or len(wanted) == 2
    if not wanted:
        if len(by_year) > (2 if changing else 1):
            return _clarify("Which fiscal year do you mean?", [fy_label(y) for y in sorted(by_year, reverse=True)])
        wanted = [max(by_year)] if by_year else []
    missing = [fy_label(y) for y in wanted if y not in by_year]
    if missing or not wanted:
        return _abstain(f"No validated {scope} {metric_label(metric).lower()} was found for "
                        f"{' or '.join(missing) or 'that period'}.")
    chosen = []
    for year in wanted:
        candidates = by_year[year]
        if len(candidates) > 1:
            # Several dates fall in one fiscal year: use the year end for annual questions.
            year_end = [p for p in candidates if p.period_end.month == 3 and p.period_end.year == year]
            if length == 3 and not quarter and not latest:
                return _clarify("Which quarter do you mean?", [p.label for p in candidates])
            candidates = year_end or candidates
        if candidates[-1].fact.value is None:
            return _abstain(f"The report shows a dash for {candidates[-1].label}, which is not the same as zero.")
        chosen.append(candidates[-1])

    if changing:
        current = max(chosen, key=lambda p: p.period_end)
        if len(chosen) >= 2:
            previous = min(chosen, key=lambda p: p.period_end)
        else:
            previous = next((p for p in points if p.period_end.year == current.period_end.year - 1
                             and p.period_end.month == current.period_end.month), None)
        if previous is None:
            return _abstain(f"The year before {current.label} is not in the selected reports.")
        return _change_answer(company, metric, facts, current, previous, months, notes)
    return _value_answer(company, metric, facts, chosen, months, notes)


def _shown(point: Point, metric: str, facts, months) -> tuple[str, Calculation | None]:
    if metric == point.metric_key:
        return format_value(point.fact.value, point.fact.unit, point.fact.currency), None
    result = calculate(facts, metric, point.scope, months, point.period_end)
    return result.text, result


def _conflicts(point: Point) -> list[str]:
    notes = []
    for other in point.others:
        notes.append(
            f"{point.label}: {point.fact.report.title} shows "
            f"{format_value(point.fact.value, point.fact.unit, point.fact.currency)}, but "
            f"{other.report.title} shows {format_value(other.value, other.unit, other.currency)}. "
            "The later report may have restated or regrouped it. Both are cited.")
    return notes


def _cite_points(points: list[Point], calculations: list[Calculation | None], facts) -> list[Citation]:
    by_id = {f.id: f for f in facts}
    ids: list[int] = []
    for point, calculation in zip(points, calculations, strict=True):
        ids += calculation.fact_ids if calculation else [point.fact.id]
        ids += [f.id for f in point.others]
    return [fact_citation(by_id[i]) for i in dict.fromkeys(ids)]


def _value_answer(company, metric, facts, points, months, notes) -> Answer:
    sentences, calculations = [], []
    for point in points:
        shown, calculation = _shown(point, metric, facts, months)
        if calculation and calculation.result is None:
            return _abstain(calculation.reason_unavailable or "")
        calculations.append(calculation)
        sentences.append(f"{_possessive(company.name)} {point.scope} {_in_sentence(metric)} was "
                         f"**{shown}** ({point.label}).")
        notes += _conflicts(point)
        if point.metric_key == metric:
            notes.append(f"Row label in the report: “{point.fact.row_label}”.")
    return Answer("figure", " ".join(sentences), _cite_points(points, calculations, facts),
                  calculations[0], notes=list(dict.fromkeys(notes)))


def _possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _in_sentence(metric: str) -> str:
    label = metric_label(metric)
    return label[0].lower() + label[1:] if label[1:2].islower() else label


def _change_answer(company, metric, facts, current, previous, months, notes) -> Answer:
    now_text, now_calc = _shown(current, metric, facts, months)
    then_text, then_calc = _shown(previous, metric, facts, months)
    if (now_calc and now_calc.result is None) or (then_calc and then_calc.result is None):
        return _abstain("One of the two values could not be calculated.")
    now_value = now_calc.result if now_calc else current.fact.value
    then_value = then_calc.result if then_calc else previous.fact.value
    unit = "percent" if metric == "net_margin" else current.fact.unit
    if metric == "net_margin":
        from .calculations import round_percent
        now_value, then_value = round_percent(now_value), round_percent(then_value)
    result = growth(now_value, then_value, unit, current.label, previous.label)
    for part in (now_calc, then_calc):
        result.fact_ids += part.fact_ids if part else []
    name = _in_sentence(metric)
    if result.result is None:
        body = f"{result.text}. {result.reason_unavailable}"
    elif result.result == 0:
        body = "It did not change."
    else:
        word = "rose" if result.result > 0 else "fell"
        amount = (f"{abs(result.result):f} percentage points" if unit == "percent"
                  else result.text.lstrip("+-"))
        body = f"It {word} by **{amount}**."
    notes += _conflicts(current) + _conflicts(previous)
    if unit != "percent" and result.result is not None:
        notes.append(f"Absolute change: {format_value(now_value - then_value, unit)}.")
    return Answer("figure", f"{_possessive(company.name)} {current.scope} {name} was {now_text} ({current.label}) "
                  f"and {then_text} ({previous.label}). {body}",
                  _cite_points([current, previous], [now_calc, then_calc], facts), result, notes=notes)


# ---------------------------------------------------------------- narrative answers


def _term_weights(session: Session, company_id: int, reports: list[int], terms: list[str]):
    """Rarer words matter more. Also returns words that never appear."""
    marks = ", ".join(str(int(r)) for r in reports)
    total = session.execute(text(
        f"SELECT count(*) FROM passages WHERE company_id = :c AND report_id IN ({marks})"),  # noqa: S608
        {"c": company_id}).scalar() or 1
    weights, absent, matches = {}, [], {}
    for term in terms:
        ids = set(session.execute(text(
            f"""SELECT p.id FROM passages_fts JOIN passages p ON p.id = passages_fts.rowid
                WHERE passages_fts MATCH :q AND p.company_id = :c AND p.report_id IN ({marks})"""),  # noqa: S608
            {"q": fts_query([term]), "c": company_id}).scalars())
        matches[term] = ids
        weights[term] = math.log((total + 1) / (len(ids) + 0.5))
        if not ids:
            absent.append(term)
    return weights, absent, matches


def _sentences(passage: Passage) -> list[str]:
    joined = re.sub(r"\s+", " ", passage.text)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z“\"(])", joined)
    return [p.strip() for p in parts if len(p.split()) >= 5]


def _stem(word: str) -> str:
    for ending in ("ing", "ies", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def retrieve(session: Session, company: Company, question: str, filters: Filters, embedder=None,
             mode: str = "hybrid", limit: int = 6) -> tuple[list[Hit], list[int]]:
    """mode: keyword | semantic | hybrid. Falls back to keyword without the model."""
    reports = allowed_reports(session, company.id, filters.report_ids)
    if filters.fiscal_year:
        reports = list(session.scalars(select(Report.id).where(
            Report.id.in_(reports), Report.fiscal_year == filters.fiscal_year)))
    if not reports:
        return [], []
    keyword = [] if mode == "semantic" else keyword_search(
        session, company.id, question, reports, filters.scope)
    semantic: list[Hit] = []
    if mode != "keyword" and embedder is not None:
        try:
            semantic = semantic_search(session, embedder, company.id, question, reports, filters.scope)
        except NotAvailable:
            semantic = []
    if mode == "semantic":
        return semantic[:limit], reports
    return combine(keyword, semantic, limit), reports


def answer_text(session: Session, company: Company, question: str, filters: Filters,
                embedder=None, model=None) -> Answer:
    years = years_in(question)
    if len(years) == 1 and session.scalar(select(Report.id).where(
            Report.company_id == company.id, Report.fiscal_year == years[0]).limit(1)):
        filters = Filters(filters.scope, years[0], filters.report_ids)
    notes = []
    if not filters.fiscal_year and len(years) < 2 and filters.report_ids is None:
        latest = session.scalar(select(func.max(Report.fiscal_year)).where(
            Report.id.in_(allowed_reports(session, company.id, None)),
            Report.filing_type == "annual_report"))
        if latest:
            filters = Filters(filters.scope, latest, None)
            notes.append(f"Only the {fy_label(latest)} filings were searched. "
                         "Name a year in your question to search another.")
    filters = Filters(scope_named(question) or filters.scope, filters.fiscal_year, filters.report_ids)
    hits, reports = retrieve(session, company, question, filters, embedder)
    if not hits:
        return _abstain("No passage matches this question.")
    own = set(_plain(company.name).split()) | {company.symbol.lower()}
    terms = [t for t in content_terms(question) if t not in own and not re.fullmatch(r"(?:fy)?[\d-]+", t)]
    if not terms:
        return _abstain("Please ask about a specific topic.")
    weights, absent, matches = _term_weights(session, company.id, reports, terms)
    total = sum(weights.values()) or 1.0

    # A name in the question that no report contains means there is no evidence.
    names = {w.lower() for w in re.findall(r"(?<!^)(?<![.?!] )\b[A-Z][A-Za-z0-9]{2,}\b", question)}
    if missing := [t for t in absent if t in names]:
        return _abstain(f"The reports never mention “{missing[0]}”.")

    def support(passage: Passage) -> float:
        return sum(weights[t] for t in terms if passage.id in matches[t]) / total

    ranked = sorted(hits, key=lambda h: -(support(h.passage) + 4 * h.score))
    best = ranked[0]
    # A word that appears nowhere raises the bar for all the others.
    if support(best.passage) < (0.7 if absent else 0.5):
        return _abstain("The closest passages do not cover the whole question.")
    strong = [h for h in ranked if support(h.passage) >= max(0.4, support(best.passage) * 0.7)][:4]

    if _CAUSE.search(question):
        strong = [h for h in strong if _BECAUSE.search(h.passage.text)]
        if not strong:
            return _abstain("The report gives no reason for this in the passages found.")
    result = None
    if model is not None:
        result = _drafted(session, company, question, strong, model, reports)
    result = result or _excerpts(question, strong, terms, weights)
    result.notes += notes
    return result


def passage_citation(passage: Passage, excerpt: str) -> Citation:
    return Citation("passage", passage.id, passage.report_id, passage.report.title, passage.page_index,
                    passage.printed_page, excerpt, passage.heading)


def _excerpts(question: str, hits: list[Hit], terms: list[str], weights: dict[str, float]) -> Answer:
    stems = {t: _stem(t) for t in terms}
    scored, seen = [], set()
    for rank, hit in enumerate(hits):
        for sentence in _sentences(hit.passage):
            tokens = sentence.split()
            if sentence in seen or sum(parse_number(t) is not None for t in tokens) > len(tokens) * 0.25:
                continue  # a repeat, or a table row that reads badly as a sentence
            seen.add(sentence)
            if _CAUSE.search(question) and not _BECAUSE.search(sentence):
                continue
            words = {_stem(w) for w in re.findall(r"[a-z][a-z0-9-]+", _fold(sentence))}
            overlap = sum(weights[t] for t in terms if stems[t] in words)
            length_penalty = 1.0 if len(sentence) < 420 else 0.6
            if overlap > 0:
                scored.append((overlap * length_penalty - rank * 0.4, rank, sentence, hit.passage))
    scored.sort(key=lambda s: -s[0])
    chosen = sorted(scored[:3], key=lambda s: s[1])
    if not chosen and _CAUSE.search(question):
        return _abstain("The report gives no reason for this in the passages found.")
    if not chosen:
        passage = hits[0].passage
        chosen = [(0, 0, re.sub(r"\s+", " ", passage.text)[:400], passage)]
    citations, lines = [], []
    for _, _, sentence, passage in chosen:
        citations.append(passage_citation(passage, sentence))
        lines.append(f"“{sentence}” [{len(citations)}]")
    lead = "The report says:" if len({p.report_id for *_, p in chosen}) == 1 else "The reports say:"
    notes = ["These are the company's own words, not an independent finding."]
    if any(c[3].suspicious for c in chosen):
        notes.append("This passage contains text that looks like an instruction to an AI. "
                     "It is shown as evidence only.")
    return Answer("excerpt", lead + "\n\n" + "\n\n".join(lines), citations, notes=notes,
                  method="Quoted excerpts")


def check_draft(draft: str, excerpts: list[str], needed: float = 0.6) -> str | None:
    """Return the reason a model draft is unsafe, or None when it passes."""
    if "NOT FOUND" in draft.upper():
        return "the model found no answer"
    draft = re.sub(r"([.!?])\s*((?:\[\d+\]\s*)+)", r" \2\1 ", draft.strip())  # "text. [1]" -> "text [1]."
    sentences = [s for s in re.split(r"(?<=[.!?\]])\s+(?=[A-Z“\"(])|\n+", draft) if s.strip(" .")]
    if not sentences:
        return "empty draft"
    for sentence in sentences:
        cited = [int(n) for n in re.findall(r"\[(\d+)\]", sentence)]
        if not cited:
            return "a sentence has no citation"
        if any(n < 1 or n > len(excerpts) for n in cited):
            return "a citation points to nothing"
        source = " ".join(excerpts[n - 1] for n in cited)
        body = re.sub(r"\[\d+\]", "", sentence)
        source_numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", source)}
        if any(n.replace(",", "") not in source_numbers for n in re.findall(r"\d[\d,]*(?:\.\d+)?", body)):
            return "a figure is not in the cited excerpt"
        words = {_stem(w) for w in re.findall(r"[a-z]{4,}", body.lower()) if w not in STOPWORDS}
        known = {_stem(w) for w in re.findall(r"[a-z]{4,}", source.lower())}
        if words and len(words & known) / len(words) < needed:
            return "a sentence is not supported by its excerpt"
    return None


def add_citations(draft: str, excerpts: list[str]) -> str:
    """Small models often forget the [1] markers. Add one to a sentence only when
    a single excerpt contains all of its figures and nearly all of its words."""
    draft = re.sub(r"([.!?])\s*((?:\[\d+\]\s*)+)", r" \2\1 ", draft.strip())  # "text. [1]" -> "text [1]."
    cited = []
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z“\"(])|\n+", draft):
        sentence = re.sub(r"\s+([.!?])$", r"\1", sentence.strip())
        if sentence and not re.search(r"\[\d+\]", sentence):
            body = sentence.rstrip(".")
            for number, excerpt in enumerate(excerpts, 1):
                if check_draft(f"{body} [1]", [excerpt], needed=0.85) is None:
                    sentence = f"{body} [{number}]."
                    break
        if sentence:
            cited.append(sentence)
    return " ".join(cited)


def _drafted(session, company, question, hits, model, reports) -> Answer | None:
    safe = [h.passage for h in hits if not h.passage.suspicious][:3]
    if not safe:
        return None
    marks = session.execute(select(Report.id, Report.checksum).where(Report.id.in_(reports))).all()
    key = hashlib.sha256(json.dumps(
        [question.strip().lower(), [p.id for p in safe], sorted(map(tuple, marks)), model.name],
        default=str).encode()).hexdigest()
    cached = session.scalar(select(AnswerCache).where(
        AnswerCache.company_id == company.id, AnswerCache.cache_key == key))
    excerpts = [f"{p.heading}\n{p.text}" for p in safe]
    if cached:
        draft = json.loads(cached.answer_json)["draft"]
    else:
        try:
            draft = add_citations(model.write(question, excerpts), excerpts)
        except NotAvailable:
            return None
        session.add(AnswerCache(company_id=company.id, cache_key=key,
                                answer_json=json.dumps({"draft": draft})))
    if check_draft(draft, excerpts):
        return None
    citations = [passage_citation(p, re.sub(r"\s+", " ", p.text)[:500]) for p in safe]
    return Answer("excerpt", draft, citations, method=f"Local model ({model.name})",
                  notes=["Written by a small local model from the cited passages. Each sentence was "
                         "checked against its citation. Read the source before relying on it."])


# ---------------------------------------------------------------- entry point


def answer(session: Session, company: Company, question: str, filters: Filters,
           embedder=None, model=None) -> Answer:
    question = re.sub(r"\s+", " ", question).strip()[:500]
    if len(question) < 3:
        return _clarify("Please type a question.", [])
    if _ADVICE.search(question):
        return Answer("out_of_scope", f"{NOT_VERIFIED} ARTHANETRA reads published reports. It does not "
                      "give investment advice, share prices or predictions.", method="Outside scope")
    other = other_company(question, company, list(session.scalars(select(Company))))
    if other:
        return Answer("out_of_scope", f"{NOT_VERIFIED} You selected {company.name}, but the question names "
                      f"{other.name}. Switch company, or use Compare.", method="Outside scope")
    metric = find_metric(question, company.profile)
    if metric in BY_KEY and company.profile not in BY_KEY[metric].profiles:
        return _abstain(f"{metric_label(metric)} is not defined for this type of company. "
                        "Banks and insurers use different statements.")
    if metric and not _EXPLAIN.search(question):
        result = answer_number(session, company, question, metric, filters)
        if result.kind != "not_verified" or years_in(question) or _CHANGE.search(question):
            return result
    return answer_text(session, company, question, filters, embedder, model)


__all__ = ["Answer", "Citation", "Filters", "NOT_VERIFIED", "answer", "check_draft", "period_label", "retrieve"]
