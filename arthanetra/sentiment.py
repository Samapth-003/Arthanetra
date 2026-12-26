"""Tone of report sentences and news headlines: positive, neutral or negative.

Two classifiers are available. "words" is a small finance word list that needs
nothing extra. "finbert" is a neural network trained on financial text and needs
requirements-ml.txt. Tone describes wording only. It does not predict a price.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import tempfile
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import Settings
from .db import Company, Fact, Headline, Passage, Report, Tone, now
from .errors import BlockedSource, InvalidDocument, NotAvailable
from .fetch import download

LABELS = ("positive", "neutral", "negative")


class Classifier(Protocol):
    name: str

    def classify(self, texts: list[str]) -> list[tuple[str, float]]: ...


# ---------------------------------------------------------------- word list

_GOOD = """achieve achieved achievement advance advanced beat beats benefit benefited best better boost boosted
bullish confident confidence delighted efficient efficiency exceed exceeded excellent favourable favorable
gain gained gains grew grow growing grown high higher highest improve improved improvement improving
increase increased increases jump jumped jumps leader leading momentum outperform outperformed positive
profitable progress rally rallied rallies rebound record recovered recovery resilient rise rises rising robust rose
soar soared soars solid stable strengthen strengthened strengthening strong stronger strongest succeed success
successful successfully surge surged surges tops up upbeat upgrade upgraded upgrades win wins won""".split()
_BAD = """adverse adversely bearish breach challenging concern concerns crash crashed cut cuts damage decline
declined declines declining decrease decreased default deficit delay delayed deteriorate deteriorated deterioration
difficult disruption disruptions down downgrade downgraded downgrades downturn drop dropped drops fail failed
failure fall fallen falling falls fell fraud headwind headwinds impairment inflationary investigation lawsuit
litigation lose loses losing loss losses low lower lowest miss missed misses negative penalties penalty plunge
plunged plunges pressure probe recession resign resigned risk sank shortage shrink shrinking slip slipped slips
slow slowdown slowed slower sluggish slump slumped slumps soft tumble tumbled tumbles uncertain
uncertainties uncertainty unfavourable volatile volatility warn warned warning warns weak weaken weakened
weaker weakness worse worst""".split()
# "Costs fell" is good news and "losses rose" is bad news, so direction words flip.
_UNWANTED = set("""attrition cost costs debt emission emissions expense expenses loss losses npa npas borrowings
provisions slippages delinquencies complaints tax taxes inflation""".split())
_RISING = set("""grew grow growing grown growth high higher highest increase increased increases jump jumped jumps rise
rises rising rose surge surged surges soar soared soars up record""".split())
_FALLING = set("""cut cuts decline declined declines declining decrease decreased drop dropped drops fall fallen
falling falls fell low lower lowest down slip slipped slips plunge plunged plunges""".split())
_NOT = {"not", "no", "never", "without", "nor", "neither", "hardly", "despite"}
_GOOD_SET, _BAD_SET = set(_GOOD), set(_BAD)
# Managing risk is ordinary business, so these phrases are left out before counting.
_ORDINARY = re.compile(
    r"\b(?:risk[- ](?:management|managed|framework|policy|policies|appetite|governance|culture|adjusted|based|function"
    r"|profile|assessment|team|group)|(?:manag\w+|mitigat\w+|monitor\w+|navigat\w+)(?: [a-z]+){0,2} "
    r"(?:risks?|volatil\w+|uncertaint\w+))\b")


class WordList:
    name = "word list v2"

    def classify(self, texts: list[str]) -> list[tuple[str, float]]:
        return [self._one(t) for t in texts]

    @staticmethod
    def _one(text: str) -> tuple[str, float]:
        words = re.findall(r"[a-z']+", _ORDINARY.sub(" ", text.lower()))
        good = bad = 0
        for i, word in enumerate(words):
            sign = 1 if word in _GOOD_SET else -1 if word in _BAD_SET else 0
            if not sign:
                continue
            near = words[max(0, i - 3):i + 4]
            if word in _RISING | _FALLING and any(w in _UNWANTED for w in near if w != word):
                sign = -1 if word in _RISING else 1
            elif word in _UNWANTED and any(w in _FALLING for w in near):
                sign = 1  # "losses fell": the loss itself is not counted as bad
            if any(w in _NOT for w in words[max(0, i - 3):i]):
                sign = -sign
            good, bad = good + (sign > 0), bad + (sign < 0)
        if good == bad:
            return "neutral", 0.0
        # The extra 1 ranks a sentence with several clear words above a sentence with only one.
        share = abs(good - bad) / (good + bad + 1)
        return ("positive" if good > bad else "negative"), round(share, 3)


# ---------------------------------------------------------------- FinBERT


class FinBert:
    """ProsusAI/finbert on the CPU. The model is downloaded once, then works offline."""

    _lock = threading.Lock()

    def __init__(self, settings: Settings):
        self.settings, self.name = settings, settings.sentiment_model
        self._loaded = None

    def _load(self):
        if self._loaded is None:
            if not importlib.util.find_spec("transformers"):
                raise NotAvailable("FinBERT is not installed. Run: pip install -r requirements-ml.txt")
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            options = {"cache_dir": str(self.settings.model_dir), "local_files_only": self.settings.models_offline}
            try:
                self._loaded = (AutoTokenizer.from_pretrained(self.name, **options),
                                AutoModelForSequenceClassification.from_pretrained(self.name, **options).eval())
            except OSError as error:
                raise NotAvailable(f"The sentiment model could not be loaded: {error}") from error
        return self._loaded

    def classify(self, texts: list[str]) -> list[tuple[str, float]]:
        import torch

        with self._lock:
            tokenizer, model = self._load()
            order = sorted(range(len(texts)), key=lambda i: len(texts[i]))  # similar lengths together
            results: list = [None] * len(texts)
            for start in range(0, len(order), 32):
                batch = order[start:start + 32]
                inputs = tokenizer([texts[i] for i in batch], padding=True, truncation=True,
                                   max_length=256, return_tensors="pt")
                with torch.inference_mode():
                    chances = model(**inputs).logits.softmax(-1)
                for i, row in zip(batch, chances, strict=True):
                    best = int(row.argmax())
                    results[i] = (model.config.id2label[best].lower(), round(float(row[best]), 3))
        return results


def make_classifier(settings: Settings) -> Classifier:
    if settings.sentiment_backend == "words":
        return WordList()
    if settings.sentiment_backend == "finbert":
        return FinBert(settings)
    raise ValueError("ARTHANETRA_SENTIMENT_BACKEND must be 'words' or 'finbert'")


# ---------------------------------------------------------------- report tone

_TOPIC = re.compile(
    r"\b(?:revenue|sales|demand|growth|grew|margins?|profits?|profitability|earnings|market|markets|customers?"
    r"|clients?|business|performance|outlook|economy|economic|orders?|deals?|competition|volumes?|exports?"
    r"|costs?|attrition|cash flows?|loans?|deposits|asset quality|premium)\b", re.I)
_RESULTS = re.compile(r"\b(?:revenue|sales|growth|grew|margins?|profits?|demand|earnings|market share)\b", re.I)
# Accounting policies, legal wording and definitions carry no tone about the business.
_RULES = re.compile(
    r"Ind AS|IFRS|pursuant|Companies Act|Regulations?\b|\bshall\b|recogni[sz]ed? (?:in|as|at|when|over)|measured at"
    r"|fair value|amorti[sz]ed|carrying amount|accounting polic|auditor|our audit|hereby|resolution"
    r"|remuneration|sitting fees|Committee|refer to note|refer note"
    r"|temporary difference|statement of profit|balance sheet|provide details", re.I)


@dataclass
class ToneItem:
    text: str
    label: str
    score: float
    passage_id: int
    page_index: int
    printed_page: str | None


@dataclass
class ReportTone:
    report: Report
    model: str
    counts: dict[str, int]
    positive: list[ToneItem] = field(default_factory=list)
    negative: list[ToneItem] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _reads_well(sentence: str) -> bool:
    """False for pieces of tables, lists and charts that were joined into one 'sentence'."""
    words = sentence.split()
    if not 10 <= len(words) <= 45 or not re.match(r"[A-Z“\"]", sentence) or not re.search(r"[a-z)”%][.!?]$", sentence):
        return False
    if re.search(r"[•*|/]{2}|[•■▪●→]|\(\d+\)|\bC in\b", sentence):
        return False
    # A sentence start in mid-sentence ("thus These upgrades") means that two columns were mixed.
    if re.search(r"\b[a-z]+ (?:The|These|This|Those|In|By|Our|We|It|With|Further|During|As|For|To)\b", sentence):
        return False
    capitals = sum(w[0].isupper() for w in words[1:])
    numbers = sum(any(c.isdigit() for c in w) for w in words)
    return capitals <= len(words) * 0.3 and numbers <= len(words) * 0.15


def report_sentences(session: Session, report_id: int, limit: int) -> list[tuple[int, int, str]]:
    """(passage, position, sentence) for business commentary, spread evenly over the report."""
    from .qa import _sentences

    # Management's commentary comes before the financial statements. The notes after them are rules and tables.
    first_statement = session.scalar(select(func.min(Fact.page_index)).where(Fact.report_id == report_id)) or 0
    wanted = select(Passage).where(Passage.report_id == report_id, Passage.suspicious.is_(False))
    if first_statement > 20:
        wanted = wanted.where(Passage.page_index < first_statement)
    found, seen = [], set()
    for passage in session.scalars(wanted.order_by(Passage.id)):
        for position, sentence in enumerate(_sentences(passage)):
            if sentence in seen or not _reads_well(sentence):
                continue
            if _TOPIC.search(sentence) and not _RULES.search(sentence):
                seen.add(sentence)
                found.append((passage.id, position, sentence))
    if len(found) > limit:
        found = [found[i * len(found) // limit] for i in range(limit)]
    return found


def tone_of_report(session: Session, report: Report, classifier: Classifier, limit: int) -> ReportTone:
    """Classify once, then read the stored result."""
    rows = select(Tone).where(Tone.report_id == report.id, Tone.model == classifier.name)
    if session.scalar(select(func.count()).select_from(rows.subquery())) == 0:
        chosen = report_sentences(session, report.id, limit)
        if chosen:
            labels = classifier.classify([s for *_, s in chosen])
            session.add_all(Tone(passage_id=p, position=n, model=classifier.name, report_id=report.id, sentence=s,
                                 label=label, score=score)
                            for (p, n, s), (label, score) in zip(chosen, labels, strict=True))
            session.flush()
    stored = list(session.scalars(rows.order_by(Tone.score.desc(), Tone.passage_id)))
    counts = Counter(t.label for t in stored)
    pages = {p.id: p for p in session.scalars(select(Passage).where(
        Passage.id.in_({t.passage_id for t in stored})))}

    def examples(label: str) -> list[ToneItem]:
        # Show ones about results first, then the most certain. One from each page, for variety.
        ranked = sorted((t for t in stored if t.label == label),
                        key=lambda t: (not _RESULTS.search(t.sentence), -t.score, -len(t.sentence)))
        best = list({pages[t.passage_id].page_index: t for t in reversed(ranked)}.values())[::-1][:3]
        return [ToneItem(t.sentence, t.label, t.score, t.passage_id, pages[t.passage_id].page_index,
                         pages[t.passage_id].printed_page) for t in best]

    return ReportTone(report, classifier.name, {k: counts[k] for k in LABELS}, examples("positive"),
                      examples("negative"))


# ---------------------------------------------------------------- headlines

NEWS_URL = ("https://api.gdeltproject.org/api/v2/doc/doc?query={query}&mode=artlist&format=json"
            "&maxrecords=75&timespan=30d&sort=datedesc")


def _tidy(title: str) -> str:
    """GDELT puts spaces around punctuation: "2 , 088" and "H - 1B"."""
    title = re.sub(r"(?<=\d) , (?=\d{3})", ",", title)
    title = re.sub(r"\s+([,.;:?!%’')])", r"\1", re.sub(r"(?<=\w) - (?=\w)", "-", title))
    return re.sub(r"\s+", " ", title).strip()[:300]


@lru_cache
def _search_name(name: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", name).strip()


def _about(title: str, company: Company) -> bool:
    """The headline itself must name the company. A mention in the article is not enough."""
    folded = f" {re.sub(r'[^a-z0-9&]+', ' ', title.lower())} "
    name = re.sub(r"[^a-z0-9&]+", " ", _search_name(company.name).lower()).strip()
    return f" {name} " in folded or bool(re.search(rf"(?<![\w&-]){re.escape(company.symbol)}(?![\w&-])", title))


def fetch_headlines(session: Session, company: Company, settings: Settings, fetch=download) -> int:
    """Replace the stored headlines with those of the last 30 days. Returns how many."""
    query = quote(f'"{_search_name(company.name)}" sourcelang:english sourcecountry:IN')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "news.json"
        for attempt in range(1, 5):
            try:
                # GDELT allows one request every five seconds, and is often busy.
                fetch(NEWS_URL.format(query=query), path, settings, starts_with=b"{", kind="news list", pause=8.0)
                break
            except BlockedSource as error:
                if attempt == 4 or "429" not in str(error):
                    raise
        try:
            articles = json.loads(path.read_text("utf-8"), strict=False).get("articles", [])
        except (json.JSONDecodeError, AttributeError) as error:
            raise InvalidDocument("The news service returned an unreadable answer.") from error
    session.execute(delete(Headline).where(Headline.company_id == company.id))
    seen: set[str] = set()
    for article in articles:
        title = _tidy(str(article.get("title", "")))
        url = str(article.get("url", ""))
        key = re.sub(r"\W", "", title.lower())
        if not title or urlsplit(url).scheme not in ("http", "https") or key in seen or url in seen \
                or not _about(title, company):
            continue
        try:
            published = datetime.strptime(article["seendate"], "%Y%m%dT%H%M%SZ")
        except (KeyError, ValueError):
            continue
        seen |= {key, url}
        session.add(Headline(company_id=company.id, url=url, title=title,
                             site=str(article.get("domain", ""))[:120], published_at=min(published, now())))
    session.flush()
    return len(seen) // 2
