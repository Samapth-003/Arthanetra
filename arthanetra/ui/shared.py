"""Pieces used by more than one page: colours, cards, bars and charts."""

from __future__ import annotations

import html
from datetime import date
from decimal import Decimal
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

import arthanetra
from arthanetra.changes import DOWN, FLAT, UP, Change, Figure, tiny_label
from arthanetra.config import get_settings
from arthanetra.errors import ArthanetraError
from arthanetra.numbers import format_value, indian_group
from arthanetra.picture import Item
from arthanetra.service import Arthanetra
from arthanetra.updates import Updater

# The dark theme. Its page, box and text colours are repeated in .streamlit/config.toml, for Streamlit's own parts.
# Soft grey-white on blue-black, without pure white or pure black. Green, red and grey are kept for changes.
PAGE, BOX, AXIS = "#13171d", "#1b212a", "#465262"
INK, MUTED, GRID, EARLIER, LINE = "#dce2e9", "#9ba7b5", "#2c3541", "#596678", "#7ab0f5"
BARS = {UP: "#43b864", DOWN: "#cc4744", FLAT: "#8391a2"}  # each colour always comes with its sign: ▲ ▼ ●
WORDS = {UP: "#6fd08a", DOWN: "#f79a94", FLAT: "#b3bdc9"}
SOFT = {UP: "#1b3325", DOWN: "#40242a", FLAT: "#2a323d"}

CSS = f"""
<style>
 .block-container {{ max-width: 1160px; padding-top: 4.6rem; }}
 h1, h2, h3 {{ letter-spacing: -0.01em; }}
 :focus-visible {{ outline: 3px solid {LINE} !important; outline-offset: 2px; }}
 /* The free host puts links to the source code here. Its menu can also switch to a light theme that these
    colours are not made for. */
 [data-testid=stToolbarActions], [data-testid=stMainMenu] {{ display: none; }}
 button[kind=primaryFormSubmit] {{ background: #2f6fd0; border-color: #2f6fd0; }}
 .chip {{ display: inline-block; border-radius: 999px; padding: .1rem .6rem; font-weight: 600; white-space: nowrap; }}
 .chip.up {{ color: {WORDS[UP]}; background: {SOFT[UP]}; }}
 .chip.down {{ color: {WORDS[DOWN]}; background: {SOFT[DOWN]}; }}
 .chip.flat {{ color: {WORDS[FLAT]}; background: {SOFT[FLAT]}; }}
 .chip.none {{ color: {MUTED}; background: transparent; padding-left: 0; font-weight: 400; }}
 .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(215px, 1fr)); gap: .8rem; }}
 .card {{ border: 1px solid {GRID}; border-radius: 10px; padding: .85rem 1rem .9rem; background: {BOX}; }}
 .card .name {{ color: {MUTED}; font-size: .92rem; }}
 .card .value {{ font-size: 1.5rem; font-weight: 650; color: {INK}; margin: .1rem 0 .35rem; line-height: 1.25; }}
 .card .value small {{ font-size: .9rem; font-weight: 400; color: {MUTED}; }}
 .pair {{ margin-top: .7rem; font-size: .84rem; color: {MUTED}; }}
 .pair .row {{ display: grid; grid-template-columns: 4.4rem 1fr; align-items: center; gap: .5rem; margin-top: .3rem; }}
 .pair .track {{ position: relative; height: 14px; }}
 .pair .bar {{ position: absolute; top: 0; height: 14px; border-radius: 0 4px 4px 0; min-width: 2px; }}
 .pair .bar.minus {{ border-radius: 4px 0 0 4px; }}
 .key {{ color: {MUTED}; font-size: .88rem; }}
 .key b {{ font-weight: 600; }}
 table.figures {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: .95rem; }}
 table.figures th {{ text-align: right; color: {MUTED}; font-weight: 600; font-size: .86rem;
   border-bottom: 1px solid {AXIS}; padding: .45rem .6rem; }}
 table.figures td {{ text-align: right; border-bottom: 1px solid {GRID}; padding: .42rem .6rem; }}
 table.figures :is(th, td):first-child {{ text-align: left; padding-left: 0; }}
 table.figures tr.main td {{ font-weight: 650; }}
 table.figures a {{ color: {LINE}; text-decoration: none; }}
 .share {{ display: flex; height: 16px; gap: 2px; margin: .35rem 0 .4rem; }}
 .share div {{ height: 16px; min-width: 2px; }}
 .share div:first-child {{ border-radius: 4px 0 0 4px; }} .share div:last-child {{ border-radius: 0 4px 4px 0; }}
 .wide {{ overflow-x: auto; }}
 [data-testid=stDialog] img {{ filter: brightness(.86); }}  /* a white page of a report would glare */
 @media (max-width: 640px) {{
   .block-container {{ padding-left: 1rem; padding-right: 1rem; }}
   h1 {{ font-size: 1.6rem !important; }}
   table.figures {{ font-size: .86rem; }} table.figures :is(th, td) {{ padding: .4rem .3rem; }}
 }}
 @media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; transition: none !important; }} }}
</style>
"""


# The online app receives new code while it runs. This number changes with the code, so that the objects
# below are then made again instead of working on with the old code.
_CODE = max(path.stat().st_mtime for path in Path(arthanetra.__file__).parent.rglob("*.py"))


@st.cache_resource(show_spinner="Opening the library", max_entries=1)
def _library(code: float) -> Arthanetra:
    core = Arthanetra(get_settings())
    core.load_starter()
    return core


@st.cache_resource(show_spinner=False, max_entries=1, on_release=Updater.stop)
def _worker(code: float) -> Updater:
    worker = Updater(service())
    if get_settings().auto_update:
        worker.start()
    return worker


def service() -> Arthanetra:
    return _library(_CODE)


def updater() -> Updater:
    return _worker(_CODE)


def pick_company(label: str = "Company"):
    """Company selector shared by the pages and stored in the page address."""
    companies = service().companies()
    symbols = [c.symbol for c in companies]
    names = {c.symbol: f"{c.name} ({c.symbol})" for c in companies}
    wanted = str(st.query_params.get("company", st.session_state.get("symbol", "INFY"))).upper()
    if wanted not in symbols:
        st.warning("That company is not in the list. Showing Infosys instead.")
        wanted = "INFY"
    symbol = st.selectbox(label, symbols, index=symbols.index(wanted), format_func=names.get, filter_mode="contains")
    if symbol != st.session_state.get("symbol"):
        # A new company starts clean, so nothing said about another one is carried over.
        st.session_state["symbol"] = symbol
        st.session_state["chat"] = []
    st.query_params["company"] = symbol
    return next(c for c in companies if c.symbol == symbol)


def profile_name(profile: str) -> str:
    return {"industrial": "Company", "bank": "Bank", "nbfc": "Non-bank lender", "insurer": "Insurer"}[profile]


# ---------------------------------------------------------------- numbers and changes


def shown(value: Decimal | None, unit: str) -> str:
    """Short form for cards, tables and labels: "75,480", "18.53" or "20.4%"."""
    if value is None:
        return "–"
    if unit == "percent":
        return f"{indian_group(value, 2 if abs(value) < 10 else 1)}%"
    if unit == "per_share":
        return indian_group(value, 2)
    return indian_group(value, 0 if abs(value) >= 100 else 2)


def chip(change: Change | None) -> str:
    """The change with its colour and sign, as HTML."""
    if change is None:
        return '<span class="chip none">No earlier figure</span>'
    return f'<span class="chip {change.direction}">{html.escape(str(change))}</span>'


def percent_change_chip(value: Decimal | None) -> str:
    from arthanetra.changes import change

    return chip(change(Decimal(100), 100 + value)) if value is not None else '<span class="chip none">No data</span>'


KEY = (f'<div class="key"><b style="color:{WORDS[UP]}">▲ Green</b> went up &nbsp; '
       f'<b style="color:{WORDS[DOWN]}">▼ Red</b> went down &nbsp; '
       f'<b style="color:{WORDS[FLAT]}">● Grey</b> changed by 2% or less</div>')


def _pair(item: Item, now_label: str, before_label: str) -> str:
    """Two bars on one scale: the earlier period in grey, the present one in the colour of its change."""
    values = [float(f.value) if f else None for f in (item.before, item.now)]
    known = [v for v in values if v is not None]
    low, high = min([0.0, *known]), max([0.0, *known])
    span = (high - low) or 1.0
    colours = [EARLIER, BARS[item.change.direction] if item.change else BARS[FLAT]]
    rows = []
    for label, figure, value, colour in zip((before_label, now_label), (item.before, item.now), values, colours,
                                            strict=True):
        if value is None:
            rows.append(f'<div class="row"><span>{label}</span><span>No figure</span></div>')
            continue
        left = 100 * ((min(value, 0) - low) / span)
        title = html.escape(f"{label}: {format_value(round(figure.value, 2), figure.unit)}")
        rows.append(f'<div class="row" title="{title}"><span>{label}</span><div class="track">'
                    f'<div class="bar{" minus" if value < 0 else ""}" style="left:{left:.1f}%;'
                    f'width:{100 * abs(value) / span:.1f}%;background:{colour}"></div></div></div>')
    return f'<div class="pair">{"".join(rows)}</div>'


def cards(items: list[Item], now_label: str, before_label: str) -> str:
    units = {"crore": " crore", "per_share": " per share", "percent": ""}
    blocks = []
    for item in items:
        value = item.now.value
        money = "₹" if item.unit != "percent" else ""
        sign = "-" if value < 0 else ""
        text = f'{sign}{money}{shown(abs(value), item.unit)}<small>{units[item.unit]}</small>'
        blocks.append(f'<div class="card"><div class="name">{html.escape(item.name)}</div>'
                      f'<div class="value">{text}</div>{chip(item.change)}{_pair(item, now_label, before_label)}</div>')
    return f'<div class="cards">{"".join(blocks)}</div>'


def page_link(figure: Figure | None) -> str:
    """Link to the page of the original filing."""
    if not figure or not figure.fact or not figure.fact.report.source_url:
        return ""
    fact = figure.fact
    place = f"{fact.report.source_url}#page={fact.page_index}" if fact.page_index else fact.report.source_url
    return (f'<a href="{html.escape(place, quote=True)}" target="_blank" rel="noopener" '
            f'title="{html.escape(fact.report.title)}">page {fact.page_index}</a>' if fact.page_index
            else f'<a href="{html.escape(place, quote=True)}" target="_blank" rel="noopener">filing</a>')


def figures_table(items: list[Item], now_label: str, before_label: str, main: set[str]) -> str:
    rows = []
    for item in items:
        star = " *" if any(f and f.worked_out.startswith("Worked out") for f in (item.now, item.before)) else ""
        unit = " (₹)" if item.unit == "per_share" else ""
        rows.append(
            f'<tr{" class=main" if item.key in main else ""}><td>{html.escape(item.name)}{unit}{star}</td>'
            f"<td>{shown(item.before.value, item.unit) if item.before else '–'}</td>"
            f"<td>{shown(item.now.value, item.unit)}</td><td>{chip(item.change)}</td>"
            f"<td>{page_link(item.now)}</td></tr>")
    head = "".join(f"<th>{name}</th>" for name in ("₹ crore", before_label, now_label, "Change", "Source"))
    return (f'<div class="wide"><table class="figures"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


# ---------------------------------------------------------------- charts


def _small(text: str) -> str:
    return f'<span style="font-size:12px;font-weight:400;color:{MUTED}">{text}</span>'


def _layout(figure: go.Figure, title: str, unit: str, height: int = 300) -> go.Figure:
    names = {"crore": "₹ crore", "per_share": "₹ per share", "percent": "%"}
    figure.update_layout(
        title={"text": f"{title}<br>{_small(names.get(unit, unit))}", "x": 0, "font": {"color": INK, "size": 16}},
        height=height, margin={"l": 4, "r": 4, "t": 66, "b": 4}, paper_bgcolor=PAGE, plot_bgcolor=PAGE,
        font={"color": MUTED, "size": 12}, barmode="group", bargap=0.35, bargroupgap=0.06,
        yaxis={"visible": False, "zeroline": True, "zerolinecolor": AXIS},
        xaxis={"type": "category", "showline": False, "tickfont": {"color": INK, "size": 12}},
        legend={"orientation": "h", "x": 1, "xanchor": "right", "y": 1.18, "yanchor": "top"},
        hoverlabel={"bgcolor": BOX, "bordercolor": AXIS, "font": {"color": INK}})
    return figure


def _label(figure: Figure, change: Change | None) -> str:
    text = shown(figure.value, figure.unit)
    if change:
        text += f'<br><b><span style="color:{WORDS[change.direction]}">{html.escape(str(change))}</span></b>'
    return text


def _room(values: list[float]) -> list[float]:
    """Space above and below the bars for their labels."""
    low, high = min([0.0, *values]), max([0.0, *values])
    span = (high - low) or 1.0
    return [low - span * (0.24 if low < 0 else 0.02), high + span * 0.26]


def year_on_year_chart(title: str, groups: list[tuple[str, Figure | None, Figure, Change | None]]) -> go.Figure:
    """For each quarter, the bar of a year before in grey, beside the bar of the quarter itself."""
    unit = groups[0][2].unit
    names = [g[0] for g in groups]
    before = [float(a.value) if a else None for _, a, _, _ in groups]
    now = [float(b.value) for _, _, b, _ in groups]
    figure = go.Figure()
    figure.add_bar(x=names, y=before, marker={"color": EARLIER, "cornerradius": 4},
                   text=[shown(a.value, unit) if a else "" for _, a, _, _ in groups], textposition="outside",
                   textfont={"color": INK}, cliponaxis=False,
                   hovertemplate="A year before %{x}<br>%{text}<extra></extra>")
    figure.add_bar(x=names, y=now, cliponaxis=False,
                   marker={"color": [BARS[c.direction] if c else BARS[FLAT] for *_, c in groups], "cornerradius": 4},
                   text=[_label(b, c) for _, _, b, c in groups], textposition="outside",
                   textfont={"color": INK}, hovertemplate="%{x}<br>%{text}<extra></extra>")
    _layout(figure, title, unit)
    figure.update_layout(showlegend=False, title={
        "text": f"{title}<br>{_small('₹ crore. Grey bar: the same quarter a year before')}"})
    figure.update_yaxes(range=_room([v for v in (*before, *now) if v is not None]))
    return figure


def sequence_chart(title: str, points: list[tuple[date, Figure, Change | None]], months: int) -> go.Figure:
    """One bar for each period, coloured by its change from the period before."""
    unit = points[0][1].unit
    figure = go.Figure(go.Bar(
        x=[tiny_label(end, months) for end, *_ in points], y=[float(f.value) for _, f, _ in points],
        marker={"color": [BARS[c.direction] if c else EARLIER for *_, c in points], "cornerradius": 4},
        text=[_label(f, c) for _, f, c in points], textposition="outside", textfont={"color": INK}, width=0.5,
        cliponaxis=False, hovertemplate="%{x}<br>%{text}<extra></extra>"))
    _layout(figure, title, unit)
    figure.update_layout(showlegend=False)
    figure.update_yaxes(range=_room([float(f.value) for _, f, _ in points]))
    return figure


def price_chart(bars) -> go.Figure:
    figure = go.Figure(go.Scatter(
        x=[b.day for b in bars], y=[float(b.close) for b in bars], mode="lines", line={"color": LINE, "width": 2},
        hovertemplate="%{x|%d %b %Y}<br>₹%{y:,.2f}<extra></extra>"))
    figure.update_layout(
        height=250, margin={"l": 4, "r": 4, "t": 10, "b": 4}, paper_bgcolor=PAGE, plot_bgcolor=PAGE,
        font={"color": MUTED}, showlegend=False, hovermode="x",
        yaxis={"gridcolor": GRID, "zeroline": False, "nticks": 5, "automargin": True, "tickprefix": "₹"},
        xaxis={"showgrid": False, "showspikes": True, "spikecolor": MUTED, "spikethickness": 1, "linecolor": AXIS,
               "showline": True, "tickformat": "%b %Y", "nticks": 6},
        hoverlabel={"bgcolor": BOX, "bordercolor": AXIS, "font": {"color": INK}})
    return figure


TONE_DIRECTION = {"positive": UP, "neutral": FLAT, "negative": DOWN}


def tone_bar(counts: dict[str, int]) -> str:
    """One bar split into positive, neutral and negative."""
    total = sum(counts.values()) or 1
    parts = "".join(f'<div style="flex:{n};background:{BARS[TONE_DIRECTION[k]]}"></div>'
                    for k, n in counts.items() if n)
    signs = {"positive": "▲", "neutral": "●", "negative": "▼"}
    words = " &nbsp; ".join(f'<b style="color:{WORDS[TONE_DIRECTION[k]]}">{signs[k]} {100 * n / total:.0f}%</b> {k}'
                            for k, n in counts.items())
    return f'<div class="share">{parts}</div><div class="key">{words}</div>'


# ---------------------------------------------------------------- evidence


@st.dialog("Source page", width="large")
def show_evidence(kind: str, item_id: int) -> None:
    """The source page with the cited cell or passage marked."""
    core = service()
    try:
        item = core.fact(item_id) if kind == "fact" else core.passage(item_id)
        report = core.report(item.report_id)
        st.markdown(f"**{report.title}**, PDF page {item.page_index}")
        with st.spinner("Getting the page"):
            st.image(core.evidence_image(kind, item_id), width="stretch")
        if report.source_url:
            st.link_button("Open the original document", f"{report.source_url}#page={item.page_index}")
    except ArthanetraError as error:
        st.error(str(error))


def esc(text: str) -> str:
    """Report text shown inside Markdown: no HTML, links or formatting from the PDF."""
    escaped = html.escape(text, quote=False)
    for mark in "\\`*_[]#$~|":
        escaped = escaped.replace(mark, "\\" + mark)
    return escaped
