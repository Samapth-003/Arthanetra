"""Pieces used by more than one page of the interface."""

from __future__ import annotations

import html
from datetime import date

import plotly.graph_objects as go
import streamlit as st

from arthanetra.auth import AdminAuth
from arthanetra.config import get_settings
from arthanetra.errors import ArthanetraError, NotAuthorised
from arthanetra.metrics import metric_label
from arthanetra.numbers import format_value, indian_group
from arthanetra.records import Point
from arthanetra.service import Arthanetra

NAVY, TEAL, INK, MUTED, GRID = "#0b1f3a", "#0f766e", "#10243e", "#51617a", "#dbe2ea"

STATUS = {"ready": "✓ Ready", "needs_review": "! Needs review", "quarantined": "✕ Quarantined",
          "failed": "✕ Failed", "validated": "✓ Checked", "corrected": "✓ Corrected",
          "rejected": "✕ Rejected"}
TONES = {"positive": "▲ Positive", "neutral": "● Neutral", "negative": "▼ Negative"}
METHODS = {"direct_text": "PDF text", "embedded_ocr": "Scanner's own OCR", "paddle_ocr": "PaddleOCR"}

CSS = f"""
<style>
 .block-container {{ max-width: 1180px; padding-top: 3.6rem; }}
 h1, h2, h3 {{ color: {NAVY}; letter-spacing: -0.01em; }}
 [data-testid="stSidebar"] {{ background: {NAVY}; }}
 [data-testid="stSidebar"] :is(p, span, label, a, summary, h2) {{ color: #eef4f8; }}
 [data-testid="stSidebar"] details[open] > summary {{ background: transparent; }}
 [data-testid="stSidebar"] a[aria-current="page"], [data-testid="stSidebar"] a:hover {{ background: #24405f; }}
 [data-testid="stSidebar"] :is(input, button) * , [data-testid="stSidebar"] input {{ color: {INK}; }}
 [data-testid="stSidebar"] button[kind="secondary"] p {{ color: {INK}; }}
 .wordmark {{ font-size: 1.35rem; font-weight: 700; letter-spacing: 0.14em; color: #ffffff !important;
   margin: 0 0 .1rem; }}
 .wordmark-sub {{ color: #a8d5d0 !important; font-size: .86rem; margin: 0 0 1rem; }}
 :focus-visible {{ outline: 3px solid #14b8a6 !important; outline-offset: 2px; }}
 .answer {{ border-left: 4px solid {TEAL}; padding: .2rem 0 .2rem 1rem; }}
 .muted {{ color: {MUTED}; }}
 .stTable td, .stTable th {{ font-variant-numeric: tabular-nums; }}
 @media (max-width: 640px) {{
   .block-container {{ padding-left: 1rem; padding-right: 1rem; }}
   h1 {{ font-size: 1.6rem !important; }}
 }}
 @media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; transition: none !important; }} }}
</style>
"""


@st.cache_resource(show_spinner="Opening the library")
def service() -> Arthanetra:
    return Arthanetra(get_settings())


@st.cache_resource
def auth() -> AdminAuth:
    return AdminAuth(get_settings())


def is_admin() -> bool:
    try:
        auth().check(st.session_state.get("token"))
        return True
    except NotAuthorised:
        return False


def attempt(action, success: str | None = None) -> bool:
    """Run an action and show a plain message if it cannot be done."""
    try:
        action()
    except ArthanetraError as error:
        st.error(str(error))
        return False
    if success:
        st.session_state["flash"] = success
    return True


def pick_company(label: str = "Company"):
    """Company selector shared by all pages and stored in the page address."""
    companies = service().companies()
    symbols = [c.symbol for c in companies]
    names = {c.symbol: f"{c.name} ({c.symbol})" for c in companies}
    wanted = str(st.query_params.get("company", st.session_state.get("symbol", "INFY"))).upper()
    if wanted not in symbols:
        st.warning("That company is not in the catalogue. Showing Infosys instead.")
        wanted = "INFY"
    symbol = st.selectbox(label, symbols, index=symbols.index(wanted), format_func=names.get,
                          filter_mode="contains")
    if symbol != st.session_state.get("symbol"):
        # A new company starts clean, so nothing said about another one is carried over.
        st.session_state["symbol"] = symbol
        st.session_state["chat"] = []
        st.session_state.pop("evidence", None)
    st.query_params["company"] = symbol
    return next(c for c in companies if c.symbol == symbol)


def profile_name(profile: str) -> str:
    return {"industrial": "Company", "bank": "Bank", "nbfc": "Non-bank lender",
            "insurer": "Insurer"}[profile]


def trend_chart(points: list[Point], ends: list[date], months: int) -> go.Figure:
    """Bars for one metric. A missing period keeps its place on the axis."""
    from arthanetra.records import period_label

    by_end = {p.period_end: p for p in points}
    unit = points[0].fact.unit
    short = [f"FY{e.year % 100:02d}" if months in (0, 12) and e.month == 3 else f"{e:%b %Y}" for e in ends]
    values = [float(by_end[e].fact.value) if e in by_end and by_end[e].fact.value is not None else None
              for e in ends]
    places = 0 if unit == "crore" else 2
    labels = [indian_group(by_end[e].fact.value, places) if v is not None else "No figure"
              for e, v in zip(ends, values, strict=True)]
    hover = [f"{period_label(e, months)}<br>{format_value(by_end[e].fact.value, unit)}" if v is not None
             else f"{period_label(e, months)}<br>No validated figure" for e, v in zip(ends, values, strict=True)]
    figure = go.Figure(go.Bar(
        x=short, y=[v if v is not None else 0 for v in values], text=labels, textposition="outside",
        marker={"color": TEAL, "cornerradius": 4}, width=0.5, hovertext=hover, hoverinfo="text",
        textfont={"color": INK, "size": 12}, cliponaxis=False))
    unit_name = {"crore": "₹ crore", "per_share": "₹ per share", "percent": "%"}.get(unit, unit)
    figure.update_layout(
        title={"text": f"{metric_label(points[0].metric_key)}<br><sup>{unit_name}</sup>", "x": 0,
               "font": {"color": NAVY, "size": 15}},
        height=270, margin={"l": 4, "r": 4, "t": 62, "b": 4}, paper_bgcolor="white", plot_bgcolor="white",
        font={"color": MUTED}, showlegend=False,
        yaxis={"visible": False, "rangemode": "tozero", "zeroline": True, "zerolinecolor": GRID},
        xaxis={"type": "category", "showline": True, "linecolor": GRID, "tickfont": {"color": INK}},
        hoverlabel={"bgcolor": NAVY, "font": {"color": "white"}})
    return figure


def price_chart(bars) -> go.Figure:
    figure = go.Figure(go.Scatter(
        x=[b.day for b in bars], y=[float(b.close) for b in bars], mode="lines", line={"color": TEAL, "width": 2},
        hovertemplate="%{x|%d %b %Y}<br>₹%{y:,.2f}<extra></extra>"))
    figure.update_layout(
        title={"text": "Closing price<br><sup>₹ per share</sup>", "x": 0, "font": {"color": NAVY, "size": 15}},
        height=300, margin={"l": 4, "r": 4, "t": 62, "b": 4}, paper_bgcolor="white", plot_bgcolor="white",
        font={"color": MUTED}, showlegend=False, hovermode="x",
        yaxis={"gridcolor": GRID, "zeroline": False, "nticks": 5, "automargin": True},
        xaxis={"showgrid": False, "showspikes": True, "spikecolor": MUTED, "spikethickness": 1, "linecolor": GRID,
               "showline": True, "tickformat": "%b %Y", "nticks": 6},
        hoverlabel={"bgcolor": NAVY, "font": {"color": "white"}})
    return figure


def tone_chart(counts: dict[str, int]) -> go.Figure:
    """Share of positive, neutral and negative wording. Labels carry the names, not only the colours."""
    total = sum(counts.values()) or 1
    colours = {"positive": TEAL, "neutral": "#c3ccd8", "negative": "#c2410c"}
    names = [TONES[k] for k in counts]
    figure = go.Figure(go.Bar(
        y=names, x=list(counts.values()), orientation="h", width=0.55,
        marker={"color": [colours[k] for k in counts], "cornerradius": 4},
        text=[f"{n} ({100 * n / total:.0f}%)" for n in counts.values()], textposition="outside",
        textfont={"color": INK, "size": 13}, cliponaxis=False, hoverinfo="skip"))
    figure.update_layout(
        height=140, margin={"l": 4, "r": 80, "t": 4, "b": 4}, paper_bgcolor="white", plot_bgcolor="white",
        showlegend=False, xaxis={"visible": False, "rangemode": "tozero"},
        yaxis={"autorange": "reversed", "tickfont": {"color": INK, "size": 13}, "automargin": True})
    return figure


@st.dialog("Evidence", width="large")
def show_evidence(kind: str, item_id: int) -> None:
    """The source page with the cited cell or passage marked."""
    core = service()
    try:
        item = core.fact(item_id) if kind == "fact" else core.passage(item_id)
        report = core.report(item.report_id)
        printed = f", printed page {item.printed_page}" if item.printed_page else ""
        st.markdown(f"**{report.title}**. PDF page {item.page_index}{printed}")
        if report.is_synthetic:
            st.warning("This is synthetic test data, not a real report.")
        if kind == "fact":
            st.markdown(f"{item.heading}  \n{item.row_label}: **{item.raw_text}** "
                        f"(original unit: {item.original_unit.replace('_', ' ')})")
        with st.spinner("Drawing the page"):
            st.image(core.evidence_image(kind, item_id), width="stretch",
                     caption=f"The highlighted area is the source. Read by: {METHODS[item.method]}.")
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
