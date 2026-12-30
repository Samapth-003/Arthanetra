"""Command line. Run `python -m arthanetra --help`."""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import time
from pathlib import Path

from .auth import ensure_password
from .config import PROJECT_ROOT, get_settings
from .errors import ArthanetraError


def _service():
    from .service import Arthanetra

    return Arthanetra(get_settings())


def cmd_init(_args) -> int:
    service = _service()
    added = service.load_starter()
    if added:
        print(f"Added the figures of {added} official filings that come with the app.")
    print(f"Ready: {len(service.companies())} companies. Database: {service.settings.db_path}")
    return 0


def cmd_password(_args) -> int:
    password = ensure_password(get_settings())
    print(f"Administrator password of the API: {password}" if password
          else "A password is already set. It is stored in the .env file, which Git ignores.")
    return 0


def cmd_update(_args) -> int:
    service = _service()
    print(f"{service.update_starter()} filings came from the project on GitHub.")
    for filing, status in service.fetch_new_results():
        print(f"{status:12} {filing.symbol:12} {filing.title}", flush=True)
    print(f"{service.update_events()} new Daily Bulletins were read for coming events.")
    return cmd_prices(argparse.Namespace(days=380))


def cmd_save_starter(_args) -> int:
    from . import starter

    service = _service()
    reports, figures = starter.save(service.database, service.settings.seed_dir / "starter")
    print(f"Saved {figures} figures from {reports} filings to data/starter.")
    return 0


def cmd_collect(args) -> int:
    """Used by .github/workflows/new-results.yml, so that the online app has every filing without being open."""
    service = _service()
    service.load_starter()
    before = service.version()
    # Many announcements hold no results. The workflow keeps this list from one run to the next.
    seen = service.settings.var_dir / "without-results.txt"
    known = seen.read_text("utf-8").split() if seen.is_file() else []
    service.skip_filings(known)
    looked_at = list(service.fetch_new_results())
    for filing, status in looked_at:
        print(f"{status:15} {filing.symbol:12} {filing.title}", flush=True)
    try:
        bulletins = service.update_events()
        print(f"{bulletins} new Daily Bulletins were read for coming events.")
    except ArthanetraError as error:  # the results that were found are saved all the same
        bulletins = 0
        print(f"The Daily Bulletin could not be read: {error}")
    without = [filing.url for filing, status in looked_at if status in ("failed", "duplicate")]
    seen.write_text("\n".join((known + without)[-2000:]), "utf-8")
    if bulletins or service.version() != before:
        return cmd_save_starter(args)
    print("Nothing new.")
    return 0


def cmd_start(args) -> int:
    settings = get_settings()
    cmd_init(args)
    commands = [[sys.executable, "-m", "streamlit", "run", str(PROJECT_ROOT / "arthanetra" / "ui" / "app.py"),
                 "--server.address", settings.host, "--server.port", str(settings.ui_port),
                 "--server.headless", "true" if args.no_browser else "false"]]
    print(f"\nOpen the app:  http://{settings.host}:{settings.ui_port}")
    if args.with_api:
        cmd_password(args)
        commands.append([sys.executable, "-m", "uvicorn", "arthanetra.api:create_app", "--factory", "--host",
                         settings.host, "--port", str(settings.api_port), "--log-level", "warning"])
        print(f"API documents: http://{settings.host}:{settings.api_port}/docs")
    print("Press Ctrl+C to stop.\n")
    # Treat "terminate" like Ctrl+C, so no server is left running.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    processes = [subprocess.Popen(c, cwd=PROJECT_ROOT) for c in commands]
    try:
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        return max((p.returncode or 0) for p in processes if p.poll() is not None)
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(10)


def cmd_import(args) -> int:
    from .ingest import ImportRequest

    path = Path(args.file)
    if not path.is_file():
        print(f"File not found: {path}")
        return 1
    report = _service().import_file(path, ImportRequest(
        args.symbol, args.type, args.fiscal_year, source_url=args.source_url, file_name=path.name,
        corrected_edition=args.corrected))
    print(f"Report {report.id}: {report.title}\nStatus: {report.status}. {report.status_note}")
    return 0


def cmd_batch(args) -> int:
    failed = 0
    for item in _service().batch({s.upper() for s in args.symbol} or None, args.retry):
        failed += item.status == "failed"
        print(f"{item.status:12} {item.symbol:10} {item.source_url}\n{'':12} {item.detail}", flush=True)
    return 1 if failed else 0


def cmd_coverage(_args) -> int:
    rows = _service().coverage()
    stored = [r for r in rows if r.annual_years or r.quarterly_reports or r.waiting]
    print(f"{len(stored)} of {len(rows)} companies have at least one report.")
    for r in stored:
        years = ", ".join(f"FY{y}" for y in r.annual_years) or "none"
        print(f"{r.symbol:12} {r.status:12} annual: {years}; quarterly reports: {r.quarterly_reports}")
    return 0


def cmd_ask(args) -> int:
    from .qa import Filters

    result = _service().ask(args.symbol, args.question, Filters(args.scope, args.fiscal_year))
    print(result.text)
    for option in result.options:
        print(f"  - {option}")
    for i, c in enumerate(result.citations, 1):
        print(f"  [{i}] {c.place}")
    for note in result.notes:
        print(f"  Note: {note}")
    return 0


def cmd_index(_args) -> int:
    print(f"Passages indexed for semantic search: {_service().build_index()}")
    return 0


def cmd_prices(args) -> int:
    stored = 0
    for day, status in _service().update_prices(args.days):
        stored += status == "stored"
        print(f"{day}  {status}", flush=True)
    print(f"Trading days added: {stored}")
    return 0


def cmd_news(args) -> int:
    service = _service()
    for symbol in args.symbol:
        print(f"{symbol.upper()}: {service.update_news(symbol)} headlines from the last 30 days")
    return 0


def cmd_reread(args) -> int:
    failed = 0
    for title, result in _service().reread({s.upper() for s in args.symbol} or None):
        failed += result.startswith("failed")
        print(f"{title}\n    {result}", flush=True)
    return 1 if failed else 0


def cmd_delete(args) -> int:
    _service().delete_report(args.report_id)
    print(f"Report {args.report_id} and everything taken from it were deleted.")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # older Windows terminals cannot print ₹ otherwise
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="arthanetra", description="Read published Indian corporate reports.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = lambda name, function, text: _command(commands, name, function, text)  # noqa: E731
    add("init", cmd_init, "Create the database and add the figures that come with the app.")
    start = add("start", cmd_start, "Start the app. It fetches prices, headlines and new results by itself.")
    start.add_argument("--no-browser", action="store_true")
    start.add_argument("--with-api", action="store_true", help="Also start the web API, for programmers.")
    add("update", cmd_update, "Fetch new results and share prices now, without opening the app.")
    add("password", cmd_password, "Create the administrator password that the web API asks for.")
    add("save-starter", cmd_save_starter, "Write the stored figures to data/starter, for sharing the app.")
    add("collect", cmd_collect, "Fetch today's results and add them to data/starter, for the online app.")
    one = add("import", cmd_import, "Read one PDF from this computer. The app itself never needs this.")
    one.add_argument("symbol")
    one.add_argument("file")
    one.add_argument("--type", default="annual_report",
                     choices=["annual_report", "annual_results", "quarterly_results"])
    one.add_argument("--fiscal-year", type=int, help="2025 means FY2024-25")
    one.add_argument("--source-url")
    one.add_argument("--corrected", action="store_true", help="This replaces an earlier edition.")
    many = add("batch", cmd_batch, "Download and import the reports in data/source_manifest.csv.")
    many.add_argument("symbol", nargs="*")
    many.add_argument("--retry", action="store_true", help="Also try reports again that you deleted.")
    add("coverage", cmd_coverage, "Show which reports are stored.")
    ask = add("ask", cmd_ask, "Ask one question.")
    ask.add_argument("symbol")
    ask.add_argument("question")
    ask.add_argument("--scope", choices=["consolidated", "standalone"])
    ask.add_argument("--fiscal-year", type=int)
    add("index", cmd_index, "Build missing vectors for semantic search.")
    prices = add("prices", cmd_prices, "Download BSE's daily price files that are missing.")
    prices.add_argument("--days", type=int, default=380, help="How many days back to go. The default is 380.")
    news = add("news", cmd_news, "Get recent headlines for one or more companies from GDELT.")
    news.add_argument("symbol", nargs="+")
    again = add("reread", cmd_reread, "Read the stored PDFs again, after an update of this app.")
    again.add_argument("symbol", nargs="*")
    remove = add("delete", cmd_delete, "Delete a report and everything taken from it.")
    remove.add_argument("report_id", type=int)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except ArthanetraError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


def _command(commands, name, function, text):
    parser = commands.add_parser(name, help=text, description=text)
    parser.set_defaults(run=function)
    return parser


if __name__ == "__main__":
    sys.exit(main())
