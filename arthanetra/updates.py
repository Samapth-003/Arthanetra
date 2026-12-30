"""Fetches share prices, headlines, new results and coming events while the app is open. Nothing has to be uploaded."""

from __future__ import annotations

import queue
import threading
import time

from .db import india_now
from .errors import ArthanetraError

NEWS_AGE = 6 * 3600  # seconds before the headlines of a company are fetched again


class Updater:
    """Two quiet helpers: one for results, events and prices, one for headlines."""

    def __init__(self, core):
        self.core = core
        self.text = ""
        self._news: queue.Queue[str] = queue.Queue()
        self._waiting: set[str] = set()
        self._asked: dict[str, float] = {}
        self._problem: dict[str, str] = {}
        self._started = False
        self._stopped = threading.Event()

    def start(self) -> None:
        if not self._started:
            self._started = True
            for work in (self._prices_and_results, self._headlines):
                threading.Thread(target=work, daemon=True, name=work.__name__).start()

    def stop(self) -> None:
        self._stopped.set()
        self._news.put("")

    # ------------------------------------------------------------ prices and results

    def _prices_and_results(self) -> None:
        while not self._stopped.is_set():
            self.run_once()
            self._stopped.wait(self.core.settings.check_results_minutes * 60)

    def run_once(self) -> None:
        notes = [self._try(self.update_results, "New results"), self._try(self.update_events, "Coming events"),
                 self._try(self.update_prices, "Share prices")]
        self.text = " ".join(n for n in notes if n)

    @staticmethod
    def _try(work, name: str) -> str:
        try:
            return work()
        except ArthanetraError as error:
            return f"{name} could not be fetched: {error}"
        except Exception as error:  # noqa: BLE001 (a fault here must not stop the later rounds)
            return f"{name} could not be fetched ({type(error).__name__})."

    def update_prices(self) -> str:
        missing = self.core.missing_price_days()
        for done, (day, _) in enumerate(self.core.update_prices(), 1):
            self.text = f"Getting share prices from BSE: {day:%d %b %Y}, {done} of {missing} days."
        last = self.core.last_price_day()
        return f"Share prices are up to {last:%d %b %Y}." if last else ""

    def update_events(self) -> str:
        self.text = "Looking for result and dividend dates on BSE."
        self.core.update_events()
        return ""

    def update_results(self) -> str:
        self.text = "Looking for new results on BSE."
        self.core.update_starter()
        found = [f"{f.symbol} (annual report)" if f.filing_type == "annual_report" else f.symbol
                 for f, status in self.core.fetch_new_results() if status == "imported"]
        more = f" New today: {', '.join(found)}." if found else ""
        return f"Last look for new results: {india_now():%d %b, %H:%M}.{more}"

    # ------------------------------------------------------------ headlines

    def want_news(self, symbol: str) -> bool:
        """Ask for the headlines of a company if they are old. True while they are on their way."""
        if self._started and symbol not in self._waiting and time.monotonic() - self._asked.get(
                symbol, -NEWS_AGE) >= NEWS_AGE:
            self._asked[symbol] = time.monotonic()
            self._waiting.add(symbol)
            self._news.put(symbol)
        return symbol in self._waiting

    def news_problem(self, symbol: str) -> str:
        return self._problem.get(symbol, "")

    def _headlines(self) -> None:
        while symbol := self._news.get():
            try:
                self.core.update_news(symbol)
                self._problem.pop(symbol, None)
            except Exception:  # noqa: BLE001 (GDELT is often busy or unreachable for a while)
                self._problem[symbol] = "The news service did not answer. The app tries again in five minutes."
                self._asked[symbol] = time.monotonic() - NEWS_AGE + 300  # try again after five minutes
            finally:
                self._waiting.discard(symbol)
