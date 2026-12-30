"""The four pages: all companies, one company, coming events, and questions."""

from __future__ import annotations

import html
from collections import Counter
from datetime import date
from decimal import Decimal

import pandas as pd
import streamlit as st

from arthanetra.changes import DOWN, FLAT, NEUTRAL, SIGNS, UP, WORDS_ONLY, short_label
from arthanetra.changes import tiny_label as tiny
from arthanetra.db import india_now
from arthanetra.errors import ArthanetraError
from arthanetra.events import DECISION, DIVIDEND, RESULTS, ex_date, quarter_before
from arthanetra.extraction.results import shift
from arthanetra.picture import CARDS, COSTS, PROFIT, QUARTER, SALES, YEAR, History, Picture, name_of
from arthanetra.qa import NOT_VERIFIED, Filters
from arthanetra.ui.shared import (
    KEY,
    WORDS,
    cards,
    esc,
    figures_table,
    percent_change_chip,
    pick_company,
    price_chart,
    profile_name,
    sequence_chart,
    service,
    show_evidence,
    shown,
    tone_bar,
    updater,
    year_on_year_chart,
)

PLAIN = {"displayModeBar": False}
# In the cached functions below, `version` must not begin with an underscore: Streamlit leaves such
# names out of the comparison, and new figures would stay invisible until the app is restarted.
VIEWS = {QUARTER: "Quarterly", YEAR: "Yearly"}
SIGN = " "  # the first column of the list: up, down or little changed


@st.cache_data(show_spinner="Reading the figures", max_entries=8)
def _summaries(version: tuple, months: int, year_ago: bool):
    return service().summaries(months, year_ago)


@st.cache_data(show_spinner=False, max_entries=200)
def _year_change(version: tuple, symbol: str) -> Decimal | None:
    return service().stock(symbol).returns.get("1 year")


@st.cache_data(show_spinner="Reading the figures", max_entries=30)
def _history(version: tuple, symbol: str) -> History:
    return service().company_history(symbol)


# ---------------------------------------------------------------- all companies


def home() -> None:
    st.title("All companies")
    core = service()
    version = core.version()
    left, middle, right = st.columns([1, 1.3, 1.3], vertical_alignment="bottom")
    months = left.segmented_control("Results", list(VIEWS), format_func=VIEWS.get, default=QUARTER, required=True)
    year_ago = True
    if months == QUARTER:
        year_ago = middle.segmented_control("Compared with", [True, False], default=True, required=True,
                                            format_func={True: "Same quarter last year", False: "Quarter before"}.get)
    kind = right.selectbox("Type", ["All", "industrial", "bank", "nbfc", "insurer"],
                           format_func=lambda k: "All types" if k == "All" else profile_name(k))
    rows = sorted((r for r in _summaries(version, months, year_ago) if kind in ("All", r.company.profile)),
                  key=lambda r: r.company.name.lower())
    known = [r for r in rows if r.profit and r.profit.change]
    count = Counter(r.profit.change.direction for r in known)
    st.html(f'<p style="font-size:1.05rem;margin:.4rem 0 .2rem">Net profit of {len(known)} companies: '
            f'<b style="color:{WORDS[UP]}">▲ {count[UP]} up</b>, '
            f'<b style="color:{WORDS[DOWN]}">▼ {count[DOWN]} down</b>, '
            f'<b style="color:{WORDS[FLAT]}">● {count[FLAT]} little changed</b></p>{KEY}')
    table = pd.DataFrame([_line(core, version, r, months) for r in rows])
    changes = ["Sales change", "Profit change", "Share price, 1 year"]
    styled = table.style.format({c: _change_text for c in changes} | {c: _amount for c in ("Sales", "Net profit")},
                                na_rep="–").map(_change_colour, subset=changes).map(_sign_colour, subset=[SIGN])
    # Pinned names stay in view on a small screen, but they are drawn dimmer, so a computer shows them normally.
    on_phone = "Mobi" in (st.context.headers.get("User-Agent") or "")
    picked = st.dataframe(
        styled, hide_index=True, width="stretch", height=min(640, 36 * (len(table) + 1) + 3), on_select="rerun",
        selection_mode="single-cell", placeholder="–", key=f"companies-{months}-{year_ago}-{kind}",
        column_config={c: st.column_config.NumberColumn(alignment="right") for c in ("Sales", "Net profit", *changes)}
        | {SIGN: st.column_config.TextColumn("", width=36, pinned=True, help="Net profit: up, down or little changed"),
           "Company": st.column_config.TextColumn(width=265, pinned=on_phone),
           "Share price, 1 year": st.column_config.NumberColumn(width=140, alignment="right")})
    # A click on a heading also marks the first cell of the table, so the first column opens nothing.
    if picked.selection.cells and picked.selection.cells[0][1] != SIGN:
        st.session_state["view"] = months
        st.switch_page(COMPANY, query_params={"company": rows[picked.selection.cells[0][0]].company.symbol})
    st.caption("Click a company to open it. Click a heading to sort. Sales and profit are in ₹ crore. "
               "Sales means total income for a bank and premium for an insurer.")
    _status(_stored())


def _line(core, version, row, months: int) -> dict:
    def value(item) -> float | None:
        return float(item.now.value) if item else None

    direction = row.profit.change.direction if row.profit and row.profit.change else None
    return {SIGN: SIGNS.get(direction, ""), "Company": row.company.name,
            "Period": tiny(row.now, months) if row.now else "No results yet",
            "Sales": value(row.sales), "Sales change": _change_number(row.sales),
            "Net profit": value(row.profit), "Profit change": _change_number(row.profit),
            "Share price, 1 year": _as_float(_year_change(version, row.company.symbol))}


def _sign_colour(sign: str) -> str:
    return next((f"color: {WORDS[d]}" for d, s in SIGNS.items() if s == sign), "")


def _as_float(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _change_number(item) -> float | None:
    """A number, so that the column can be sorted. "Now a loss" and the like get places beyond the percentages."""
    if item is None or item.change is None:
        return None
    if item.change.percent is None:
        return next(place for place, text in WORDS_ONLY.items() if text == item.change.text)
    return float(item.change.percent)


def _direction(value: float) -> str:
    if abs(round(value, 1)) <= NEUTRAL or WORDS_ONLY.get(value) == "Loss about the same":
        return FLAT
    return UP if value > 0 else DOWN


def _change_text(value: float) -> str:
    return f"{SIGNS[_direction(value)]} {WORDS_ONLY[value] if value in WORDS_ONLY else f'{value:+,.1f}%'}"


def _amount(value: float) -> str:
    return shown(Decimal(str(value)), "crore")


def _change_colour(value: float) -> str:
    return "" if pd.isna(value) else f"color: {WORDS[_direction(value)]}; font-weight: 600"


def _stored() -> tuple:
    figures, last_report, _, _, last_event = service().version()
    return figures, last_report, last_event, service().prices_stage()


@st.fragment(run_every=20)
def _status(shown: tuple) -> None:
    """What the app is fetching by itself. The page is drawn again when there is something new to show."""
    if _stored() != shown:
        st.rerun()
    if text := updater().text:
        st.caption(text)


# ---------------------------------------------------------------- coming events


def _in_days(day: date) -> str:
    days = (day - india_now().date()).days
    return {0: "Today", 1: "Tomorrow"}.get(days, f"In {days} days")


def _long(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B %Y}"


def _what(event) -> str:
    """The event in a few words: "Q3 FY27 results"."""
    if event.kind == RESULTS:
        quarter = quarter_before(event.day)
        return f"{tiny(quarter, QUARTER)}{' and full year' if quarter.month == 3 else ''} results"
    return "Dividend record date" if event.kind == DIVIDEND else "Board meeting about a dividend"


def _details(event) -> str:
    if event.kind != DIVIDEND:
        return event.detail
    amount = f"₹{event.amount} per share" if event.amount else "Amount not announced"
    late = ex_date(event.day)
    return f"{event.detail.removesuffix(' dividend')}. {amount}. Ex-date {late:%a} {late.day} {late:%b}"


def _coming_line(symbol: str) -> str:
    parts = [f"{_what(e)} on **{e.day.day} {e.day:%B %Y}** ({_in_days(e.day).lower()})"
             for c, e in service().coming_events() if c.symbol == symbol]
    return f":material/event: Coming: {', '.join(parts)}." if parts else ""


def events() -> None:
    st.title("Coming events")
    kinds = {"All": (RESULTS, DIVIDEND, DECISION), "Results": (RESULTS,), "Dividends": (DIVIDEND, DECISION)}
    chosen = st.segmented_control("Show", list(kinds), default="All", required=True)
    found = service().coming_events()
    rows = [(c, e) for c, e in found if e.kind in kinds[chosen] or chosen == "Dividends" and "ividend" in e.detail]
    if rows:
        first = rows[0][1].day
        names = [c.name for c, e in rows if e.day == first]
        st.markdown(f"Next: **{', '.join(dict.fromkeys(names))}** on {_long(first)} ({_in_days(first).lower()}).")
        table = pd.DataFrame([{"Date": e.day, "Company": c.name, "Event": _what(e), "When": _in_days(e.day),
                               "Details": _details(e), "Source": e.source_url} for c, e in rows])
        picked = st.dataframe(
            table, hide_index=True, width="stretch", height=min(720, 35 * (len(table) + 1) + 2), on_select="rerun",
            selection_mode="single-cell", key=f"events-{chosen}",
            column_config={"Date": st.column_config.DateColumn(format="ddd D MMM", width=95),
                           "Company": st.column_config.TextColumn(width=175),
                           "Event": st.column_config.TextColumn(width=150),
                           "When": st.column_config.TextColumn(width=85),
                           "Details": st.column_config.TextColumn(width=380),
                           "Source": st.column_config.LinkColumn(display_text="BSE", width=60)})
        # A click on a heading marks the first cell, and a click on the source opens that instead.
        if picked.selection.cells and picked.selection.cells[0][1] not in ("Date", "Source"):
            st.switch_page(COMPANY, query_params={"company": rows[picked.selection.cells[0][0]][0].symbol})
        st.caption("Click a company to open it, or a heading to sort. A dividend goes to everyone who owns the share "
                   "on the record date. Whoever buys on the ex-date or later does not get it. This app works out the "
                   "ex-date from the record date. It knows weekends, but not other market holidays.")
    else:
        st.info("No coming dates are known yet. They appear here when BSE publishes them.")
    if chosen != "Dividends":
        _undated()
    st.caption("Dates come from BSE's Daily Bulletin and from the companies' own announcements. Companies can still "
               "change them. This is not advice to buy or sell.")
    _status(_stored())


def _undated() -> None:
    season = service().results_season()
    if season.undated:
        quarter = short_label(season.quarter, QUARTER)
        with st.expander(f"{len(season.undated)} companies have no date for {quarter} yet"):
            st.write(f"The rules of SEBI, the market regulator, allow them until {_long(season.last_day)}. A date "
                     "usually appears here one to three weeks before the results.")
            st.write(", ".join(c.name for c in season.undated) + ".")
    st.caption("BSE Limited is not in this list, because it announces its own dates only on NSE's website.")


# ---------------------------------------------------------------- one company


def company() -> None:
    chosen = pick_company("Search a company")
    st.title(chosen.name)
    if line := _coming_line(chosen.symbol):
        st.markdown(line)
    history = _history(service().version(), chosen.symbol)
    if any(history.scopes(m) for m in VIEWS):
        _results(history)
    else:
        st.info(_why_nothing(chosen))
    st.divider()
    st.header("Stock analysis")
    coming = service().prices_stage() < 2
    st.fragment(_stock, run_every=10 if coming else None)(chosen, coming)
    _sentiment(chosen)
    st.caption("Everything here describes the past, from company filings, BSE prices and news headlines. "
               "It is not a prediction, and not advice to buy or sell.")
    _status(_stored())


def _why_nothing(chosen) -> str:
    if chosen.symbol == "BSE":
        return "BSE files its own results only on NSE's website, which this app cannot read yet."
    return "No results of this company are stored yet. They appear here when the app finds them."


def _results(history: History) -> None:
    first, second, third, fourth = st.columns([1, 1.35, 1.35, 1], vertical_alignment="bottom")
    symbol = history.company.symbol
    views = [m for m in VIEWS if history.scopes(m)]
    start = st.session_state.get("view", QUARTER)
    months = first.segmented_control("Results", views, format_func=VIEWS.get, required=True,
                                     default=start if start in views else views[0], key=f"view-{symbol}")
    st.session_state["view"] = months
    scopes = history.scopes(months)
    names = {"consolidated": "Whole group", "standalone": "Parent only"}
    scope = scopes[0]
    if len(scopes) > 1:
        scope = fourth.selectbox("Covers", scopes, format_func=names.get, key=f"scope-{symbol}-{months}")
    periods = history.periods(scope, months)
    now = second.selectbox("Quarter" if months == QUARTER else "Financial year", periods,
                           format_func=lambda d: short_label(d, months),
                           key=f"now-{symbol}-{months}-{scope}-{periods[0]}")  # a newer period is chosen when it comes
    choices = history.earlier(scope, months, now)
    if not choices:
        third.selectbox("Compared with", ["No earlier figures"], disabled=True, key=f"none-{symbol}-{months}")
        before = shift(now, -12)
    else:
        before = third.selectbox("Compared with", choices, format_func=lambda d: short_label(d, months),
                                 key=f"before-{symbol}-{months}-{scope}-{now}")
    view = history.picture(scope, months, now, before)
    now_label, before_label = tiny(now, months), tiny(before, months)
    profile = history.company.profile
    st.html(f'<p style="font-size:1.08rem;margin:.3rem 0 .1rem">{_sentence(view, before_label)}</p>{KEY}')
    chosen = [item for key in CARDS[profile] if (item := view.item(key))]
    st.html(cards(chosen, now_label, before_label))
    _charts(history, view)
    st.subheader(f"{now_label} against {before_label}")
    st.html(figures_table(view.items, now_label, before_label, {SALES[profile], PROFIT[profile]}))
    notes = []
    if any(f and f.worked_out.startswith("Worked out") for i in view.items for f in (i.now, i.before)):
        notes.append("* One of the two is worked out from the half-year or full-year total, because the filing does "
                     "not print that quarter by itself.")
    if any(i.key in COSTS for i in view.items):
        notes.append("For costs, tax and bad loans, green only means a higher number. It is not good news.")
    st.caption("  \n".join(notes))


def _sentence(view: Picture, before_label: str) -> str:
    """"Revenue went up 8.2% and net profit went down 3.1% against Q2 FY26." """
    parts = []
    for key in (SALES[view.company.profile], PROFIT[view.company.profile]):
        item = view.item(key)
        if not item or not item.change:
            continue
        moved = item.change
        said = {UP: "went up", DOWN: "went down", FLAT: "hardly changed"}[moved.direction]
        if moved.percent is None:
            detail = f": {moved.text.lower()}"
        else:
            detail = f" ({abs(moved.percent):.1f}%)" if moved.direction == FLAT else f" {abs(moved.percent):,.1f}%"
        parts.append(f'{item.name} <b style="color:{WORDS[moved.direction]}">{html.escape(said + detail)}</b>')
    if not parts:
        return "There is no earlier period to compare with."
    return " and ".join([parts[0], *(p[0].lower() + p[1:] for p in parts[1:])]) + f" against {before_label}."


def _charts(history: History, view: Picture) -> None:
    profile = history.company.profile
    draw = _by_year if view.months == YEAR else _by_quarter if view.before == shift(view.now, -12) else _in_order
    for column, key in zip(st.columns(2), (SALES[profile], PROFIT[profile]), strict=True):
        figure = draw(history, view, key)
        if figure:
            column.plotly_chart(figure, config=PLAIN, key=f"chart-{key}")


def _by_quarter(history: History, view: Picture, key: str):
    """The last four quarters, each beside the same quarter of the year before."""
    groups = []
    for back in (-9, -6, -3, 0):
        end = shift(view.now, back)
        pair = history.picture(view.scope, QUARTER, end, shift(end, -12)).item(key)
        if pair and (pair.before or not back):
            groups.append((tiny(end, QUARTER), pair.before, pair.now, pair.change))
    if not groups:
        return None
    return year_on_year_chart(f"{name_of(key)}, quarter by quarter", groups)


def _in_order(history: History, view: Picture, key: str):
    """The latest quarters one after another."""
    return _sequence(history, view, key, QUARTER, 3, f"{name_of(key)}, quarter after quarter")


def _by_year(history: History, view: Picture, key: str):
    return _sequence(history, view, key, YEAR, 12, f"{name_of(key)} by year")


def _sequence(history: History, view: Picture, key: str, months: int, step: int, title: str):
    row = history.table(view.scope, months).get(key, {})
    points = []
    for end in sorted(d for d in row if d <= view.now)[-6:]:
        pair = history.picture(view.scope, months, end, shift(end, -step)).item(key)
        points.append((end, row[end], pair.change if pair else None))
    return sequence_chart(title, points, months) if points else None


# ---------------------------------------------------------------- share price


def _stock(chosen, was_coming: bool) -> None:
    core, coming = service(), service().prices_stage() < 2
    if was_coming and not coming:
        st.rerun()
    stock = core.stock(chosen.symbol)
    if stock.last is None or len(stock.bars) < 20 and coming:
        st.info("BSE does not list its own shares, so its price files have no BSE share price."
                if chosen.symbol == "BSE" else "Share prices are being fetched. They appear here in about a minute.")
        return
    last = stock.last
    moves = "".join(f'<div><div class="key">{name}</div>{percent_change_chip(value)}</div>'
                    for name, value in stock.returns.items())
    earnings = core.price_to_earnings(chosen.symbol, stock)
    span = "Lowest and highest " + ("in a year" if stock.full_year else f"since {stock.bars[0].day:%d %b %Y}")
    facts = [f"{span}: ₹{shown(stock.low.low, 'per_share')} to ₹{shown(stock.high.high, 'per_share')}"]
    if earnings and earnings.result is not None:
        facts.append(f"Price is {earnings.result:.1f} times the last full year's earnings per share")
    st.html(f'<div style="display:flex;flex-wrap:wrap;gap:1.6rem;align-items:flex-end">'
            f'<div><div class="key">Closing price, {last.day:%d %b %Y}</div>'
            f'<div style="font-size:1.6rem;font-weight:650">₹{shown(last.close, "per_share")}</div></div>{moves}</div>'
            f'<div class="key" style="margin-top:.5rem">{html.escape(". ".join(facts))}.</div>')
    st.plotly_chart(price_chart(stock.bars), config=PLAIN, key="price-chart")
    for note in stock.notes + ["More days are still being added to this chart."] * coming:
        st.caption(note)


# ---------------------------------------------------------------- sentiment


def _sentiment(chosen) -> None:
    core = service()
    st.divider()
    st.header("Sentiment analysis")
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("News, last 30 days")
        coming = updater().want_news(chosen.symbol)
        st.fragment(_news, run_every=4 if coming else None)(chosen.symbol, coming)
    with right:
        st.subheader("Annual report")
        try:
            tone = core.report_tone(chosen.symbol)
        except ArthanetraError as error:
            st.caption(str(error))
            tone = None
        if tone is None or not tone.total:
            st.caption("No annual report with comments about the business is stored for this company.")
        else:
            st.html(tone_bar(tone.counts))
            st.caption(f"{tone.total} sentences about the business, {tiny(tone.report.period_end, YEAR)}. "
                       "Companies write their own reports, so they usually sound positive.")
            with st.expander("Read the strongest sentences"):
                for sign, items in (("▲", tone.positive), ("▼", tone.negative)):
                    for item in items:
                        place = f"page {item.page_index}"
                        if tone.report.source_url:
                            place = f"[{place}]({tone.report.source_url}#page={item.page_index})"
                        st.markdown(f"{sign} {esc(item.text)} ({place})")
    st.caption("A computer judges the wording of each sentence, and about one in five is wrong.")


def _news(symbol: str, was_coming: bool) -> None:
    core, coming = service(), updater().want_news(symbol)
    if was_coming and not coming:
        st.rerun()
    news = core.news_tone(symbol)
    if not news.items:
        st.caption("Looking for recent headlines." if coming else updater().news_problem(symbol)
                   or "No headline of the last 30 days names this company.")
        return
    if len(news.items) >= 5:  # a percentage of one or two headlines would mislead
        st.html(tone_bar(news.counts))
    look = {"positive": ("▲", WORDS[UP]), "neutral": ("●", WORDS[FLAT]), "negative": ("▼", WORDS[DOWN])}
    lines = [f'<li style="margin:.35rem 0;list-style:none"><b style="color:{look[label][1]}">{look[label][0]}</b> '
             f'<a href="{html.escape(h.url, quote=True)}" target="_blank" rel="noopener nofollow" '
             f'style="color:inherit">{html.escape(h.title)}</a> '
             f'<span class="key">{html.escape(h.site)}, {h.published_at:%d %b}</span></li>'
             for h, label in news.items]
    st.html(f'<ul style="padding:0;margin:.5rem 0 0">{"".join(lines[:5])}</ul>')
    if len(lines) > 5:
        with st.expander(f"{len(lines) - 5} more headlines"):
            st.html(f'<ul style="padding:0;margin:0">{"".join(lines[5:])}</ul>')


# ---------------------------------------------------------------- questions

EXAMPLES = {
    "bank": ["What was the net profit?", "How did net profit change in the latest quarter?",
             "What does the report say about digital banking?"],
    "insurer": ["What was the gross premium?", "How did gross premium change in the latest quarter?",
                "What does the report say about customers?"],
    "other": ["What was the revenue from operations?", "How did net profit change in the latest quarter?",
              "What does the report say about demand?"],
}


def ask() -> None:
    st.title("Ask about a company")
    chosen = pick_company()
    core = service()
    chat = st.session_state.setdefault("chat", [])
    asked = None
    examples = EXAMPLES.get(chosen.profile, EXAMPLES["other"])
    for column, example in zip(st.columns(len(examples)), examples, strict=True):
        if column.button(example, width="stretch"):
            asked = example
    with st.form("question", clear_on_submit=True, border=False):
        left, right = st.columns([5, 1], vertical_alignment="bottom")
        typed = left.text_input("Your question", max_chars=500, placeholder="How did revenue change in FY2025-26?")
        if right.form_submit_button("Ask", type="primary", width="stretch"):
            asked = typed
    if asked and asked.strip():
        try:
            if not core.has_text(chosen.symbol):
                with st.spinner(f"Getting the annual report of {chosen.name}. This takes about a minute, once."):
                    core.fetch_text(chosen.symbol)
        except ArthanetraError as error:
            st.warning(f"The annual report could not be fetched, so only figures can be answered. {error}")
        with st.spinner("Checking the reports"):
            try:
                usual = Filters(core.main_scope(chosen.symbol, asked), latest=True)
                chat.insert(0, (chosen.symbol, asked, core.ask(chosen.symbol, asked, usual)))
            except Exception as error:  # noqa: BLE001 (show a message instead of a stack trace)
                st.error(f"The question could not be answered: {error}")
    mine = [(n, q, a) for n, (s, q, a) in enumerate(chat) if s == chosen.symbol]
    if not mine:
        st.caption(f"Answers come only from the official filings of {chosen.name}, with a link to the page.")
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
            st.write("Add one of these to your question: " + ", ".join(result.options) + ".")
        for note in result.notes:
            st.caption(note)
        for i, citation in enumerate(result.citations, 1):
            left, right = st.columns([5, 1], vertical_alignment="center")
            left.markdown(f"[{i}] {esc(citation.place)}")
            if right.button("Show page", key=f"cite-{number}-{i}", width="stretch"):
                show_evidence(citation.kind, citation.id)


HOME = st.Page(home, title="All companies", icon=":material/list:", default=True)
COMPANY = st.Page(company, title="Company", icon=":material/domain:", url_path="company")
EVENTS = st.Page(events, title="Coming events", icon=":material/event:", url_path="events")
ASK = st.Page(ask, title="Ask", icon=":material/search:", url_path="ask")
