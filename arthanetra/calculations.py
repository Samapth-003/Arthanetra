"""Growth, margin and other arithmetic. Decimal only, with inputs shown."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .numbers import format_value


@dataclass
class Calculation:
    name: str
    formula: str
    inputs: dict[str, str]
    result: Decimal | None
    text: str
    reason_unavailable: str | None = None
    fact_ids: list[int] = field(default_factory=list)


def round_percent(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def growth(current: Decimal | None, previous: Decimal | None, unit: str,
           current_label: str = "current", previous_label: str = "previous") -> Calculation:
    """Growth in percent = 100 x (current - previous) / previous."""
    inputs = {current_label: format_value(current, unit), previous_label: format_value(previous, unit)}
    formula = f"100 × ({current_label} − {previous_label}) ÷ {previous_label}"
    if current is None or previous is None:
        return Calculation("growth", formula, inputs, None, "Not available",
                           "One of the two values is not reported.")
    change = current - previous
    shown = f"{format_value(change, unit)}"
    if unit == "percent":
        return Calculation("change", f"{current_label} − {previous_label}", inputs, change,
                           f"{change:+f} percentage points")
    if previous <= 0:
        why = "zero" if previous == 0 else "negative"
        return Calculation("growth", formula, inputs, None, f"Changed by {shown}",
                           f"A percentage is not meaningful because the earlier value is {why}.")
    result = 100 * change / previous
    return Calculation("growth", formula, inputs, result, f"{round_percent(result):+f}%")


def net_margin(profit: Decimal | None, revenue: Decimal | None) -> Calculation:
    inputs = {"Profit for the period": format_value(profit, "crore"),
              "Revenue from operations": format_value(revenue, "crore")}
    formula = "100 × Profit for the period ÷ Revenue from operations"
    if profit is None or revenue is None:
        return Calculation("net margin", formula, inputs, None, "Not available",
                           "Profit or revenue is not reported.")
    if revenue <= 0:
        return Calculation("net margin", formula, inputs, None, "Not available",
                           "Revenue is not positive, so a margin has no meaning.")
    result = 100 * profit / revenue
    return Calculation("net margin", formula, inputs, result, f"{round_percent(result):f}%")


def add_up(name: str, parts: dict[str, Decimal | None], signs: dict[str, int] | None = None) -> Calculation:
    """Sum of reported parts. If any part is missing, there is no answer."""
    signs = signs or {}
    formula = " ".join(("− " if signs.get(k, 1) < 0 else "+ ") + k for k in parts).removeprefix("+ ")
    inputs = {k: format_value(v, "crore") for k, v in parts.items()}
    if any(v is None for v in parts.values()):
        return Calculation(name, formula, inputs, None, "Not available", "A part is not reported.")
    total = sum((v * signs.get(k, 1) for k, v in parts.items()), Decimal(0))
    return Calculation(name, formula, inputs, total, format_value(total, "crore"))


def ratio(name: str, top_label: str, top: Decimal | None, bottom_label: str, bottom: Decimal | None,
          unit: str = "crore", percent: bool = True, top_unit: str | None = None) -> Calculation:
    """top / bottom, as a percentage or as a plain multiple."""
    inputs = {top_label: format_value(top, top_unit or unit), bottom_label: format_value(bottom, unit)}
    formula = f"{'100 × ' if percent else ''}{top_label} ÷ {bottom_label}"
    if top is None or bottom is None:
        return Calculation(name, formula, inputs, None, "Not available", "One of the two values is not reported.")
    if bottom <= 0:
        return Calculation(name, formula, inputs, None, "Not available",
                           f"{bottom_label} is not positive, so this has no meaning.")
    result = top / bottom * (100 if percent else 1)
    return Calculation(name, formula, inputs, result, f"{round_percent(result):f}{'%' if percent else ' times'}")
