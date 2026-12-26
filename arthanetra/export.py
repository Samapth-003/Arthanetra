"""CSV downloads and a printable summary page."""

from __future__ import annotations

import csv
import io
from datetime import date
from html import escape

from .metrics import metric_label
from .numbers import format_value, parse_number
from .records import period_label
from .service import CompanyView

LIMITATIONS = (
    "Figures come from the reports listed below and are shown as first reported unless a note says "
    "otherwise. Blank means no validated figure was found. It does not mean zero. "
    "This is a study aid, not investment advice.")


def safe_cell(value) -> str:
    """Stop a spreadsheet from running text as a formula.

    Cells starting with = + - @ tab or return get a leading apostrophe.
    Ordinary negative numbers are left alone.
    """
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") and parse_number(text) is None:
        return "'" + text
    if text.lstrip()[:1] in ("=", "@") and text[:1].isspace():
        return "'" + text
    return text


def view_csv(view: CompanyView) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(["symbol", "company", "metric", "row_label", "period", "period_end", "scope", "value", "unit",
                     "original_text", "original_unit", "kind", "other_reported_values", "report", "pdf_page",
                     "printed_page", "source", "extraction", "review_status"])
    for key, points in view.rows.items():
        for p in points:
            f = p.fact
            others = "; ".join(f"{o.value} ({o.report.title})" for o in p.others)
            row = [view.company.symbol, view.company.name, metric_label(key), f.row_label, p.label,
                   p.period_end.isoformat(), p.scope, "" if f.value is None else format(f.value, "f"),
                   f"{f.currency} {f.unit}", f.raw_text, f.original_unit, "reported", others, f.report.title,
                   f.page_index, f.printed_page, f.report.source_url or f.report.source_file, f.method,
                   f.review_status]
            writer.writerow([safe_cell(c) for c in row])
    for key, values in view.calculated.items():
        for end, c in values.items():
            unit = "percent" if key == "net_margin" else "INR crore"
            row = [view.company.symbol, view.company.name, metric_label(key), c.formula,
                   period_label(end, view.months), end.isoformat(), view.scope, format(round(c.result, 4), "f"),
                   unit, "", "", "calculated", "", "", "", "", "", "", ""]
            writer.writerow([safe_cell(c) for c in row])
    return "\ufeff" + buffer.getvalue()  # the mark lets Excel read ₹ and é correctly


def view_html(view: CompanyView, printed_on: date | None = None) -> str:
    printed_on = printed_on or date.today()
    heads = "".join(f"<th scope='col'>{escape(period_label(e, view.months))}</th>" for e in view.periods)
    body, sources, notes = [], {}, []
    for key, points in view.rows.items():
        by_end = {p.period_end: p for p in points}
        cells = []
        for end in view.periods:
            point = by_end.get(end)
            if point is None:
                cells.append("<td class='gap'>No figure</td>")
                continue
            number = sources.setdefault(point.fact.report_id, (len(sources) + 1, point.fact.report))[0]
            cells.append(f"<td>{escape(format_value(point.fact.value, point.fact.unit, point.fact.currency))}"
                         f"<small>[{number}] p.{point.fact.page_index}</small></td>")
            for other in point.others:
                notes.append(f"{metric_label(key)}, {point.label}: {other.report.title} shows "
                             f"{format_value(other.value, other.unit, other.currency)}.")
        body.append(f"<tr><th scope='row'>{escape(metric_label(key))}</th>{''.join(cells)}</tr>")
    for key, values in view.calculated.items():
        cells = "".join(f"<td>{escape(values[e].text)}</td>" if e in values else "<td class='gap'>No figure</td>"
                        for e in view.periods)
        body.append(f"<tr class='calc'><th scope='row'>{escape(metric_label(key))}</th>{cells}</tr>")
    source_items = "".join(
        f"<li value='{n}'>{escape(r.title)}. {escape(r.reporting_standard)}. "
        f"{'Published ' + r.published_on.strftime('%d %b %Y') + '. ' if r.published_on else ''}"
        f"{escape(r.source_url or r.source_file or 'Local file')}"
        f"{' <strong>SYNTHETIC TEST DATA</strong>' if r.is_synthetic else ''}</li>"
        for n, r in sorted(sources.values(), key=lambda s: s[0]))
    note_items = "".join(f"<li>{escape(n)}</li>" for n in dict.fromkeys(notes))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{escape(view.company.name)} summary</title>
<style>
 body {{ font: 13px/1.5 system-ui, sans-serif; color: #10243e; margin: 32px; }}
 h1 {{ font-size: 22px; margin: 0; }} h2 {{ font-size: 15px; margin-top: 24px; }}
 table {{ border-collapse: collapse; width: 100%; margin-top: 16px; }}
 th, td {{ border-bottom: 1px solid #cfd8e3; padding: 6px 8px; text-align: right; vertical-align: top; }}
 th[scope=row], thead th:first-child {{ text-align: left; }}
 td small {{ display: block; color: #51617a; }} .gap {{ color: #51617a; font-style: italic; }}
 .calc th {{ font-weight: 400; }} li {{ overflow-wrap: anywhere; }}
 @media print {{ body {{ margin: 0; }} tr {{ break-inside: avoid; }} }}
</style></head><body>
<p>ARTHANETRA</p><h1>{escape(view.company.name)} ({escape(view.company.symbol)})</h1>
<p>{escape(view.scope.capitalize())} figures. Money in ₹ crore, earnings per share in ₹.
 Printed on {printed_on:%d %b %Y}.</p>
<table><thead><tr><th scope="col">Item</th>{heads}</tr></thead><tbody>{''.join(body)}</tbody></table>
<h2>Sources</h2><ol>{source_items}</ol>
{f'<h2>Differences between reports</h2><ul>{note_items}</ul>' if note_items else ''}
<h2>Limits of this summary</h2><p>{LIMITATIONS}</p>
</body></html>"""
