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
        expect(page.locator("[data-testid=stDataFrame]")).to_be_visible(timeout=WAIT)
        save(page, folder, "1-all-companies")

        page.goto(f"{address}/company?company={symbol}")
        settle(page)
        for title in ("Stock analysis", "Sentiment analysis"):
            expect(page.get_by_role("heading", name=title)).to_be_visible(timeout=WAIT)
        expect(page.locator(".card").first).to_be_visible(timeout=WAIT)
        settle(page)
        save(page, folder, "2-company-quarter")
        page.get_by_role("radio", name="Yearly").click()
        settle(page)
        save(page, folder, "3-company-year")

        page.goto(f"{address}/ask?company={symbol}")
        settle(page)
        page.get_by_label("Your question").fill("How did net profit change in the latest quarter?")
        page.get_by_role("button", name="Ask", exact=True).click()
        show = page.get_by_role("button", name="Show page").first  # the report is downloaded first
        expect(show).to_be_visible(timeout=5 * WAIT)
        settle(page)
        save(page, folder, "4-ask")
        show.click()
        expect(page.locator("[data-testid=stDialog] img")).to_be_visible(timeout=WAIT)
        page.wait_for_timeout(1500)
        page.screenshot(path=folder / "5-source-page.png")
        print("ok   5-source-page", flush=True)

        page.goto(f"{address}/events")
        settle(page)
        expect(page.get_by_text("Dates come from BSE")).to_be_visible(timeout=WAIT)
        save(page, folder, "6-coming-events")

        phone = browser.new_page(viewport={"width": 390, "height": 900})
        for number, (name, place) in enumerate((("all-companies", ""), ("company", f"company?company={symbol}"),
                                                ("coming-events", "events")), start=7):
            phone.goto(f"{address}/{place}")
            settle(phone)
            save(phone, folder, f"{number}-{name}-on-a-phone")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("symbol", nargs="?", default="INFY")
    parser.add_argument("--address", default="http://127.0.0.1:8501")
    parser.add_argument("--folder", type=Path, default=Path("screens"))
    args = parser.parse_args()
    check(args.address, args.symbol.upper(), args.folder)
    sys.exit(0)
