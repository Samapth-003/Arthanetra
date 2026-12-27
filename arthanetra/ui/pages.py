"""The six pages of the interface."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import streamlit as st

from arthanetra.errors import ArthanetraError
from arthanetra.export import LIMITATIONS, view_csv, view_html
from arthanetra.ingest import FILING_TYPES, fy_label
from arthanetra.metrics import BY_KEY, metric_label
from arthanetra.numbers import format_value, indian_group
from arthanetra.qa import NOT_VERIFIED, Filters
from arthanetra.records import metric_months, period_label
from arthanetra.service import ImportRequest
from arthanetra.ui.shared import (
    METHODS,
    STATUS,
    TONES,
    attempt,
    esc,
    is_admin,
    pick_company,
    price_chart,
    profile_name,
    service,
    show_evidence,
    tone_chart,
    trend_chart,
)

HEADLINE = {
    "industrial": ["revenue_from_operations", "profit_for_year", "cash_flow_operating", "eps_basic"],
    "nbfc": ["revenue_from_operations", "profit_for_year", "total_assets", "eps_basic"],
    "insurer": ["total_income", "profit_for_year", "total_assets", "eps_basic"],
    "bank": ["bank_interest_earned", "bank_net_profit", "bank_advances", "bank_gross_npa_pct"],
}


def overview() -> None:
    st.title("Overview")
    rows = service().coverage()
    stored = [r for r in rows if r.annual_years or r.quarterly_reports]
    expected = service().expected_years()
    st.write(f"{len(stored)} of {len(rows)} companies have imported reports. A company being listed here "
             "does not mean that its reports are available.")
    left, right = st.columns([2, 1])
    query = left.text_input("Search by name or symbol", placeholder="Infosys or INFY")
    status = right.selectbox("Status", ["All", "Complete", "Partial", "Needs review", "No reports"])
    shown = [r for r in service().coverage(query) if status == "All" or r.status == status]
    if not shown:
        st.info("No company matches. Try a shorter name or choose All.")
        return
    st.dataframe(
        [{"Company": r.name, "Symbol": r.symbol, "Type": profile_name(r.profile), "Status": r.status,
          "Annual reports": ", ".join(f"FY{y % 100:02d}" for y in r.annual_years) or "None",
          "Missing years": ", ".join(f"FY{y % 100:02d}" for y in r.missing_years) or "None",
          "Quarterly reports": r.quarterly_reports} for r in shown],
        hide_index=True, width="stretch", height=min(560, 38 * (len(shown) + 1)))
    st.caption(f"Missing years are counted from FY{expected[0] % 100:02d} to FY{expected[-1] % 100:02d}, "
               "the last five completed fiscal years. FY25 means April 2024 to March 2025.")


def _scope_and_length(options: dict, key: str) -> tuple[str, int]:
    left, right = st.columns(2)
    scope = left.radio("Scope", options["scopes"], format_func=str.capitalize, horizontal=True,
                       key=f"{key}-scope", help="Consolidated covers the whole group. "
                       "Standalone covers only the parent company.")
    names = {12: "Full year", 9: "Nine months", 6: "Six months", 3: "Quarter", 15: "Fifteen months"}
    months = right.radio("Period length", options["months"], horizontal=True, key=f"{key}-months",
                         format_func=lambda m: names.get(m, f"{m} months"))
    return scope, months


def _no_figures(symbol: str) -> None:
    st.info("No checked figures are stored for this company yet. An administrator can add its report "
            "in the Report library.")
    waiting = len(service().review_queue(symbol))
    if waiting:
        st.warning(f"{waiting} figures for this company are waiting for review.")


def company() -> None:
    chosen = pick_company()
    st.title(chosen.name)
    st.caption(f"{chosen.symbol} · {profile_name(chosen.profile)}")
    _figures(chosen)
    _stock(chosen)
    _sentiment(chosen)


def _figures(chosen) -> None:
    options = service().options(chosen.symbol)
    if not options["scopes"]:
        _no_figures(chosen.symbol)
        return
    scope, months = _scope_and_length(options, chosen.symbol)
    view = service().company_view(chosen.symbol, scope, months)
    if not view.rows:
        st.info(f"There are no {scope} figures for this period length.")
        return
    if any(p.fact.report.is_synthetic for v in view.rows.values() for p in v):
        st.warning("Some figures below come from synthetic test data, not from a real report.")
    # Leave a visible place for each year that is missing between two known years.
    ends = view.periods
    if months == 12 and all(e.month == 3 for e in ends):
        ends = [date(y, 3, 31) for y in range(ends[0].year, ends[-1].year + 1)]
    charts = [k for k in HEADLINE[chosen.profile] if k in view.rows]
    for start in range(0, len(charts), 2):
        for column, key in zip(st.columns(2), charts[start:start + 2], strict=False):
            column.plotly_chart(trend_chart(view.rows[key], ends, metric_months(key, months)),
                                config={"displayModeBar": False}, key=f"chart-{key}")

    st.subheader("All figures")
    st.caption("Money in ₹ crore. “No figure” means that none was found or checked. It does not mean zero.")
    table = []
    for key, points in view.rows.items():
        by_end = {p.period_end: p for p in points}
        table.append({"Item": metric_label(key), **{
            period_label(e, months): (format_value(by_end[e].fact.value, by_end[e].fact.unit)
                                      + (" †" if by_end[e].others else "")) if e in by_end else "No figure"
            for e in reversed(ends)}})
    for key, values in view.calculated.items():
        table.append({"Item": metric_label(key), **{
            period_label(e, months): values[e].text if e in values else "No figure" for e in reversed(ends)}})
    st.dataframe(table, hide_index=True, width="stretch", height=min(640, 38 * (len(table) + 1)))

    differing = [(k, p) for k, v in view.rows.items() for p in v if p.others]
    if differing:
        with st.expander(f"† {len(differing)} figures differ between reports"):
            for key, p in differing:
                others = "; ".join(f"{format_value(o.value, o.unit)} in {o.report.title}" for o in p.others)
                st.markdown(f"**{metric_label(key)}, {p.label}:** {format_value(p.fact.value, p.fact.unit)} in "
                            f"{p.fact.report.title}; {others}.")
            st.caption("A later report may restate or regroup an earlier year. The table shows the figure "
                       "from the report written for that year.")

    st.subheader("Check a figure")
    left, right = st.columns(2)
    key = left.selectbox("Item", list(view.rows), format_func=metric_label)
    points = view.rows[key]
    point = right.selectbox("Period", points[::-1], format_func=lambda p: p.label)
    st.write(BY_KEY[key].description)
    change = service().growth_of(points).get(point.period_end)
    if change:
        st.markdown(f"Change from one year earlier: **{change.text}**. "
                    + (change.reason_unavailable or f"Formula: {change.formula}"))
    fact = point.fact
    st.markdown(f"Reported as “{esc(fact.raw_text)}” in {fact.report.title}, PDF page {fact.page_index}. "
                f"Status: {STATUS[fact.review_status]}.")
    if st.button("Show the source page", type="primary"):
        show_evidence("fact", fact.id)


def _stock(chosen) -> None:
    core = service()
    st.divider()
    st.header("Stock analysis")
    st.caption("What past prices and published figures show. This is not a prediction, and not advice to buy or sell.")
    stock = core.stock(chosen.symbol)
    if stock.last is None:
        if chosen.symbol == "BSE":
            st.info("BSE does not list its own shares, so its price files have no BSE share price.")
        else:
            st.info("No share prices are stored yet. To download BSE's daily price files, run this in the "
                    "terminal: python -m arthanetra prices")
    else:
        _prices(core, chosen, stock)
    period, ratios = core.key_ratios(chosen.symbol)
    if ratios:
        st.subheader("Key ratios")
        st.caption(f"Calculated from {period}.")
        st.dataframe([{"Ratio": c.name, "Value": c.text if c.result is not None else "Not available",
                       "How it is worked out": c.reason_unavailable or c.formula} for c in ratios],
                     hide_index=True, width="stretch")


def _prices(core, chosen, stock) -> None:
    last = stock.last
    signed = lambda v: "No data" if v is None else f"{v:+.1f}%"  # noqa: E731
    age = (date.today() - last.day).days
    if age > 7:
        st.warning(f"The latest stored price is {age} days old. Run: python -m arthanetra prices")
    st.plotly_chart(price_chart(stock.bars), config={"displayModeBar": False}, key="price-chart")
    for note in stock.notes:
        st.info(note)
    for column, (name, value) in zip(st.columns(len(stock.returns)), stock.returns.items(), strict=True):
        column.metric(f"Change over {name}", signed(value))
    span = "52-week" if stock.full_year else f"Since {stock.bars[0].day:%d %b %Y},"
    earnings = core.price_to_earnings(chosen.symbol, stock)
    rupees = lambda v: format_value(v.quantize(Decimal("0.01")), "per_share").removesuffix(" per share")  # noqa: E731
    table = [
        ("Last closing price", rupees(last.close), f"{last.day:%d %b %Y}"),
        (f"{span} high", rupees(stock.high.high), f"{stock.high.day:%d %b %Y}"),
        (f"{span} low", rupees(stock.low.low), f"{stock.low.day:%d %b %Y}"),
        ("Yearly volatility", signed(stock.volatility).lstrip("+"),
         "How much daily prices moved up and down, scaled to one year"),
        ("Deepest fall", signed(stock.deepest_fall), f"From {stock.fall_from:%d %b %Y} to {stock.fall_to:%d %b %Y}"),
        ("Average daily volume on BSE", f"{indian_group(Decimal(stock.average_volume))} shares",
         "Last three months. NSE volume is not included"),
    ]
    if earnings:
        table.append(("Price to earnings", earnings.text, earnings.reason_unavailable or earnings.formula))
    st.dataframe([{"Measure": a, "Value": b, "Details": c} for a, b, c in table], hide_index=True, width="stretch")
    st.caption("Source: BSE daily price files. Dividends are not included in the changes.")


def _tone_row(counts: dict[str, int]) -> None:
    key = "tone-" + "-".join(str(v) for v in counts.values())
    st.plotly_chart(tone_chart(counts), config={"displayModeBar": False}, key=key)


def _sentiment(chosen) -> None:
    core = service()
    st.divider()
    st.header("Sentiment analysis")
    st.caption("Whether the wording is positive, neutral or negative. A computer judges each sentence and gets about "
               "one in five wrong. Good wording does not mean a good investment.")
    st.subheader("Recent news")
    if is_admin() and st.button("Get recent headlines"):
        with st.spinner("Asking the GDELT news index"):
            if attempt(lambda: core.update_news(chosen.symbol)):
                st.rerun()
    news = core.news_tone(chosen.symbol)
    if news.items:
        _tone_row(news.counts)
        st.dataframe([{"Date": h.published_at.date(), "Tone": TONES[label], "Headline": h.title, "Site": h.site,
                       "Link": h.url} for h, label in news.items], hide_index=True, width="stretch",
                     height=min(420, 38 * (len(news.items) + 1)),
                     column_config={"Link": st.column_config.LinkColumn(display_text="Open")})
        st.caption("Only headlines that name the company are kept. Source: GDELT.")
    else:
        st.info("No headlines are stored for this company. An administrator can get them with the button in this "
                "section. Only the company name is sent to GDELT, a public news index.")
    st.subheader("Annual report")
    with st.spinner("Reading the tone of the report"):
        try:
            tone = core.report_tone(chosen.symbol)
        except ArthanetraError as error:
            st.error(str(error))
            return
    if tone is None or not tone.total:
        st.info("No annual report with business commentary is stored for this company yet.")
        return
    st.write(f"{tone.total} sentences about the business in {tone.report.title}.")
    _tone_row(tone.counts)
    for title, items in (("Most positive sentences", tone.positive), ("Most negative sentences", tone.negative)):
        if items:
            st.markdown(f"**{title}**")
        for item in items:
            left, right = st.columns([5, 1])
            left.markdown(f"“{esc(item.text)}”  \nPDF page {item.page_index}")
            if right.button("Show page", key=f"tone-{item.passage_id}-{item.label}-{hash(item.text)}"):
                show_evidence("passage", item.passage_id)
    st.caption(f"Companies write their own reports, so they usually sound positive. Method: {tone.model}.")


def library() -> None:
    st.title("Report library")
    if message := st.session_state.pop("flash", None):
        (st.warning if "✕" in message or "! " in message else st.success)(message)
    if is_admin():
        listing, adding, reviewing = st.tabs(["Reports", "Add a report", "Review figures"])
        with adding:
            _add_report()
        with reviewing:
            _review()
    else:
        listing = st.container()
        st.caption("Sign in as administrator, in the sidebar, to add, review or remove reports.")
    with listing:
        _reports()


def _reports() -> None:
    core = service()
    every = core.reports()
    if not every:
        st.info("The library is empty. Sign in as administrator in the sidebar, then add a report.")
        return
    a, b, c = st.columns(3)
    symbols = sorted({r.company.symbol for r in every})
    symbol = a.selectbox("Company", ["All", *symbols], key="lib-company")
    kind = b.selectbox("Type", ["All", *FILING_TYPES], format_func=lambda k: FILING_TYPES.get(k, k))
    status = c.selectbox("Status", ["All", "ready", "needs_review", "quarantined"],
                         format_func=lambda s: STATUS.get(s, s))
    found = [r for r in every if symbol in ("All", r.company.symbol) and kind in ("All", r.filing_type)
             and status in ("All", r.status)]
    if not found:
        st.info("No report matches these filters.")
        return
    st.dataframe([{"No.": r.id, "Report": r.title + (" (synthetic)" if r.is_synthetic else "")
                   + (" (replaced)" if r.superseded else ""), "Status": STATUS[r.status], "Pages": r.page_count,
                   "Period end": r.period_end, "Imported": r.imported_at.date()} for r in found],
                 hide_index=True, width="stretch")
    report = st.selectbox("Inspect a report", found, format_func=lambda r: f"{r.id}. {r.title}")
    if report.status_note:
        st.warning(report.status_note)
    left, right = st.columns([1, 1])
    with left:
        facts = core.report_facts(report.id)
        st.table({
            "Reporting standard": report.reporting_standard,
            "Published": report.published_on.strftime("%d %b %Y") if report.published_on else "Not known",
            "Source file": report.source_file or "Downloaded",
            "Figures read": str(len(facts)),
            "Pages read by OCR": str(report.ocr_pages),
            "Checksum (SHA-256)": report.checksum[:16] + "…",
        })
        if report.source_url:
            st.link_button("Open the original document", report.source_url)
        if is_admin():
            _manage(report)
    with right:
        first = facts[0].page_index if facts else 1
        page = st.number_input("PDF page", 1, report.page_count, first, key=f"page-{report.id}")
        with st.spinner("Drawing the page"):
            boxes = [(f.x0, f.y0, f.x1, f.y1) for f in facts if f.page_index == page]
            st.image(core.page_image(report.id, page, boxes, dpi=90), width="stretch",
                     caption="Highlighted cells are the figures that were read from this page.")


def _manage(report) -> None:
    core = service()
    if report.status == "quarantined":
        with st.form(f"release-{report.id}"):
            st.markdown("**Release from quarantine**")
            reason = st.text_input("Reason")
            corrected = st.checkbox("This replaces an earlier edition for the same period")
            if st.form_submit_button("Release") and attempt(
                    lambda: core.release_report(report.id, reason, corrected), "The report was released."):
                st.rerun()
    with st.expander("Delete this report"):
        st.write("This removes the PDF, its figures, passages, search vectors and saved answers. "
                 "It cannot be undone.")
        sure = st.checkbox("I want to delete it", key=f"sure-{report.id}")
        if st.button("Delete report", disabled=not sure, key=f"delete-{report.id}") and attempt(
                lambda: core.delete_report(report.id), f"{report.title} was deleted."):
            st.session_state["chat"] = []
            st.rerun()


def _add_report() -> None:
    core = service()
    companies = core.companies()
    with st.form("upload", clear_on_submit=False):
        chosen = st.selectbox("Company", companies, filter_mode="contains",
                              format_func=lambda c: f"{c.name} ({c.symbol})",
                              index=next(i for i, c in enumerate(companies) if c.symbol == "INFY"))
        left, right = st.columns(2)
        kind = left.selectbox("Type", list(FILING_TYPES), format_func=FILING_TYPES.get)
        years = [None, *range(date.today().year + 1, 2009, -1)]
        year = right.selectbox("Fiscal year", years,
                               format_func=lambda y: "Read it from the document" if y is None else fy_label(y))
        file = st.file_uploader("PDF from this computer", type="pdf")
        url = st.text_input("Or a link to the PDF on an approved site",
                            help="Approved: " + ", ".join(sorted(core.settings.host_allowlist)))
        corrected = st.checkbox("This replaces an earlier edition for the same period")
        submitted = st.form_submit_button("Add report", type="primary")
    if submitted:
        if bool(file) == bool(url.strip()):
            st.error("Choose a PDF or paste a link, but not both.")
            return
        request = ImportRequest(chosen.symbol, kind, year, file_name=file.name if file else None,
                                corrected_edition=corrected)
        with st.spinner("Reading the report. A 400-page report takes about half a minute."):
            def run():
                report = (core.import_bytes(file.getvalue(), request) if file
                          else core.import_url(url.strip(), request))
                st.session_state["flash"] = f"{report.title}: {STATUS[report.status]}. {report.status_note}"
            if attempt(run):
                st.rerun()
    st.caption("PDFs stay on this computer. Nothing is sent to another service.")
    items = core.batch_status()
    if items:
        st.subheader("Last batch import")
        st.dataframe([{"Company": i.symbol, "Result": i.status.replace("_", " "), "Detail": i.detail,
                       "Source": i.source_url} for i in items], hide_index=True, width="stretch")


def _review() -> None:
    core = service()
    queue = core.review_queue()
    if not queue:
        st.success("No figures are waiting for review.")
        return
    st.write(f"{len(queue)} figures are waiting. They are not used in answers or charts until you decide.")
    fact = st.selectbox("Figure", queue, format_func=lambda f: (
        f"{f.report.company.symbol}, {metric_label(f.metric_key)}, "
        f"{period_label(f.period_end, max(f.months, 0)) if f.period_end else 'period unknown'}, {f.scope}: "
        f"{f.raw_text}"))
    st.warning(fact.review_note)
    left, right = st.columns([1, 1])
    with right:
        st.image(core.evidence_image("fact", fact.id), width="stretch",
                 caption=f"PDF page {fact.page_index}. Read by: {METHODS[fact.method]}.")
    with left, st.form(f"review-{fact.id}"):
        action = st.radio("Decision", ["approve", "correct", "reject"], format_func={
            "approve": "The figure is right", "correct": "Correct it", "reject": "Do not use it"}.get)
        st.caption("The next four fields are used only when you correct the figure.")
        value = st.text_input("Number as printed", value="" if fact.raw_value is None else f"{fact.raw_value:f}")
        units = ["crore", "lakh", "million", "thousand", "rupee"]
        unit = st.selectbox("Unit", units, index=units.index(fact.original_unit)
                            if fact.original_unit in units else 0, disabled=fact.unit in ("per_share", "percent"))
        scopes = ["consolidated", "standalone"]
        scope = st.selectbox("Scope", scopes, index=scopes.index(fact.scope) if fact.scope in scopes else 0)
        end = st.date_input("Period end", value=fact.period_end or fact.report.period_end)
        reason = st.text_input("Reason (kept in the history)")
        if st.form_submit_button("Save decision", type="primary"):
            def run():
                extra = {}
                if action == "correct":
                    try:
                        printed = Decimal(value.replace(",", "")) if value.strip() else None
                    except InvalidOperation:
                        from arthanetra.errors import InvalidDocument
                        raise InvalidDocument("The number is not valid.") from None
                    extra = {"printed_value": printed, "unit": unit, "scope": scope, "period_end": end}
                core.review(fact.id, action, reason, **extra)
            if attempt(run, "The decision was saved."):
                st.rerun()
    history = core.history(fact.id)
    if history:
        st.dataframe([{"When": h.changed_at, "Action": h.action, "From": str(h.old_value),
                       "To": str(h.new_value), "Reason": h.reason} for h in history], hide_index=True)


EXAMPLES = {
    "bank": ["What was the net profit?", "How did deposits change?", "What does the report say about credit risk?"],
    "other": ["What was the revenue from operations?", "How did revenue change year on year?",
              "What does the report say about cybersecurity risk?"],
}


def ask() -> None:
    st.title("Ask ARTHANETRA")
    chosen = pick_company()
    core = service()
    options = core.options(chosen.symbol)
    left, right = st.columns(2)
    scope = left.selectbox("Scope", [None, "consolidated", "standalone"], key="ask-scope",
                           format_func=lambda s: s.capitalize() if s else "Ask me if it matters")
    years = sorted({r.fiscal_year for r in core.reports(chosen.symbol) if r.fiscal_year}
                   | set(options["years"]), reverse=True)
    year = right.selectbox("Fiscal year", [None, *years], key="ask-year",
                           format_func=lambda y: fy_label(y) if y else "Ask me if it matters")
    chat = st.session_state.setdefault("chat", [])
    st.caption("Try one of these:")
    asked = None
    examples = EXAMPLES["bank" if chosen.profile == "bank" else "other"]
    for column, example in zip(st.columns(len(examples)), examples, strict=True):
        if column.button(example, width="stretch"):
            asked = example
    with st.form("question", clear_on_submit=True):
        typed = st.text_input("Your question", max_chars=500,
                              placeholder="How did consolidated revenue change in FY2024-25?")
        if st.form_submit_button("Ask", type="primary"):
            asked = typed
    if asked and asked.strip():
        with st.spinner("Checking the reports"):
            try:
                result = core.ask(chosen.symbol, asked, Filters(scope, year))
                chat.insert(0, (chosen.symbol, asked, result))
            except Exception as error:  # noqa: BLE001 (show a message instead of a stack trace)
                st.error(f"The question could not be answered: {error}")
    mine = [(n, q, a) for n, (s, q, a) in enumerate(chat) if s == chosen.symbol]
    if not mine:
        st.info(f"Answers use only the stored reports of {chosen.name}. Every answer links to its page.")
        return
    if st.button("Clear chat"):
        st.session_state["chat"] = []
        st.rerun()
    for number, question, result in mine:
        _show_answer(len(chat) - number, question, result)


def _show_answer(number: int, question: str, result) -> None:
    with st.container(border=True):
        st.markdown(f"**{esc(question)}**")
        if result.kind == "figure":
            st.markdown(result.text)
        elif result.kind == "not_verified":
            st.markdown(NOT_VERIFIED)
        else:
            st.markdown(esc(result.text))
        if result.options:
            st.write("Add one of these to your question, or set it above: " + ", ".join(result.options) + ".")
        for note in result.notes:
            st.caption(note)
        if result.calculation:
            with st.expander("Formula and inputs"):
                st.markdown(esc(result.calculation.formula))
                st.table(result.calculation.inputs)
        for i, citation in enumerate(result.citations, 1):
            left, right = st.columns([4, 1])
            left.markdown(f"[{i}] {esc(citation.place)}  \n:gray[{esc(citation.excerpt[:180])}]")
            if right.button("Show page", key=f"cite-{number}-{i}"):
                show_evidence(citation.kind, citation.id)
        st.caption(f"Method: {result.method}")


def compare() -> None:
    st.title("Compare")
    st.write("Put two to four companies side by side. Items with different definitions are not compared.")
    core = service()
    companies = {c.symbol: c for c in core.companies()}
    stored = [r.symbol for r in core.coverage() if r.annual_years or r.quarterly_reports]
    symbols = st.multiselect("Companies", list(companies), max_selections=4, placeholder="Choose 2 to 4",
                             key="compare", filter_mode="contains",
                             format_func=lambda s: companies[s].name + ("" if s in stored else " (no reports)"))
    if len(symbols) < 2:
        st.info("Choose at least two companies to start.")
        return
    available = [y for s in symbols for y in core.options(s)["years"]]
    years = sorted(set(available), reverse=True)
    if not years:
        st.info("None of these companies has checked annual figures yet.")
        return
    left, right = st.columns(2)
    shared = max(years, key=lambda y: (available.count(y), y))  # the year most of them have
    year = left.selectbox("Fiscal year", years, index=years.index(shared), format_func=fy_label)
    scope = right.radio("Scope", ["consolidated", "standalone"], format_func=str.capitalize, horizontal=True)
    found, rows = core.compare(symbols, year, scope)
    if not rows:
        st.info(f"There are no {scope} figures for {fy_label(year)}.")
        return
    st.dataframe([{"Item": r.label, **{companies[c.symbol].name: c.shown for c in r.cells}} for r in rows],
                 hide_index=True, width="stretch", height=min(640, 38 * (len(rows) + 1)))
    reasons = {}
    for row in rows:
        for cell in row.cells:
            if cell.reason:
                reasons.setdefault(f"{companies[cell.symbol].name}: {cell.reason}", []).append(row.label)
    if reasons:
        with st.expander("Why some cells are empty or marked", expanded=len({c.profile for c in found}) > 1):
            for reason, labels in reasons.items():
                st.markdown(f"**{reason}**  \n{', '.join(labels)}")
    st.caption("This shows what each company reported. It is not a ranking or a recommendation.")
    cited = {f"{r.label}, {companies[c.symbol].name}": c.fact for r in rows for c in r.cells
             if c.fact and c.value is not None}
    if cited:
        pick = st.selectbox("Check a figure", list(cited))
        if st.button("Show the source page", type="primary"):
            show_evidence("fact", cited[pick].id)


def export() -> None:
    st.title("Export")
    chosen = pick_company()
    options = service().options(chosen.symbol)
    if not options["scopes"]:
        _no_figures(chosen.symbol)
        return
    scope, months = _scope_and_length(options, f"export-{chosen.symbol}")
    view = service().company_view(chosen.symbol, scope, months)
    if not view.rows:
        st.info(f"There are no {scope} figures for this period length.")
        return
    name = f"arthanetra-{chosen.symbol.replace('&', 'and')}-{scope}"
    left, right = st.columns(2)
    left.download_button("Download CSV", view_csv(view).encode("utf-8"), f"{name}.csv", "text/csv",
                         type="primary", width="stretch")
    page = view_html(view)
    right.download_button("Download printable summary", page.encode("utf-8"), f"{name}.html", "text/html",
                          width="stretch")
    st.caption("Open the summary in a browser and press Ctrl+P to print it or save it as a PDF.")
    st.write(LIMITATIONS)
    st.subheader("Preview")
    st.iframe(page, height=620)
