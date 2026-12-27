"""Open every screen of the running app in a real browser and save a picture of each.

    python -m pip install playwright
    python -m playwright install chromium
    python -m arthanetra start --no-browser      (in another terminal)
    python scripts/check_screens.py INFY

It stops with an error if a screen shows an exception or misses its main content.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

WAIT = 60_000  # milliseconds. The first screen is slow while Python loads.


def settle(page: Page) -> None:
    """Wait until Streamlit has finished drawing, then look for errors."""
    page.wait_for_selector("h1", timeout=WAIT)
    page.wait_for_timeout(1500)
    expect(page.locator("[data-testid=stStatusWidget]")).to_have_count(0, timeout=WAIT)
    errors = page.locator("[data-testid=stException]")
    if errors.count():
        raise AssertionError(f"{page.url} shows an error:\n{errors.first.inner_text()}")


def save(page: Page, folder: Path, name: str) -> None:
    # Streamlit scrolls inside the page, so the window is made as tall as the content.
    height = page.evaluate("document.querySelector('[data-testid=stMain]')?.scrollHeight || 900")
    page.set_viewport_size({"width": page.viewport_size["width"], "height": min(max(900, height + 40), 6000)})
    page.wait_for_timeout(1500)
    page.screenshot(path=folder / f"{name}.png")
    page.set_viewport_size({"width": page.viewport_size["width"], "height": 900})
    print("ok  ", name, flush=True)


def check(address: str, symbol: str, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})

        page.goto(address)
        settle(page)
        search = page.get_by_label("Search by name or symbol")
        search.fill(symbol)
        search.press("Enter")
        settle(page)
        save(page, folder, "1-overview")

        page.goto(f"{address}/company?company={symbol}")
        settle(page)
        for title in ("Stock analysis", "Sentiment analysis"):
            expect(page.get_by_role("heading", name=title)).to_be_visible(timeout=WAIT)
        settle(page)
        save(page, folder, "2-company")
        page.get_by_role("button", name="Show the source page").first.click()
        expect(page.locator("[data-testid=stDialog] img")).to_be_visible(timeout=WAIT)
        page.wait_for_timeout(1500)
        page.screenshot(path=folder / "3-source-page.png")
        print("ok   3-source-page", flush=True)

        page.goto(f"{address}/ask?company={symbol}")
        settle(page)
        question = page.get_by_label("Your question")
        question.fill("What was consolidated revenue from operations?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.wait_for_timeout(4000)
        settle(page)
        save(page, folder, "4-ask")

        for number, place in enumerate(("compare", "library", "export"), start=5):
            page.goto(f"{address}/{place}")
            settle(page)
            save(page, folder, f"{number}-{place}")

        phone = browser.new_page(viewport={"width": 390, "height": 900})
        phone.goto(f"{address}/company?company={symbol}")
        settle(phone)
        save(phone, folder, "8-company-on-a-phone")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("symbol", nargs="?", default="INFY")
    parser.add_argument("--address", default="http://127.0.0.1:8501")
    parser.add_argument("--folder", type=Path, default=Path("screens"))
    args = parser.parse_args()
    check(args.address, args.symbol.upper(), args.folder)
    sys.exit(0)
