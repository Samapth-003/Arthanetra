from datetime import date
from decimal import Decimal as D

import pytest

from arthanetra.calculations import add_up, growth, net_margin, round_percent
from arthanetra.export import safe_cell
from arthanetra.extraction.statements import fiscal_year_of
from arthanetra.numbers import detect_currency, detect_unit, format_value, indian_group, parse_number, to_crore


@pytest.mark.parametrize("text,value", [
    ("1,62,990", D(162990)), ("162,990", D(162990)), ("462489,35,35", D(4624893535)), ("(1,272)", D(-1272)),
    ("-45", D(-45)), ("(64.50)", D("-64.50")), ("64.50", D("64.50")), ("₹1,000", D(1000)), ("0", D(0)),
    ("1.33%", D("1.33")), ("153,670*", D(153670))])
def test_reads_numbers(text, value):
    assert parse_number(text).value == value


@pytest.mark.parametrize("text", ["-", "–", "—"])
def test_a_dash_is_missing_not_zero(text):
    assert parse_number(text).value is None and parse_number(text).is_dash


@pytest.mark.parametrize("text", ["", "abc", "(1,272", "1,272)", "2.2.1", "1,2", "O5", "l,234", "31,"])
def test_refuses_damaged_numbers(text):
    assert parse_number(text) is None


def test_unit_conversion():
    assert to_crore(D(16299000), "lakh") == D(162990)
    assert to_crore(D(1629900), "million") == D(162990)
    assert to_crore(D(4624893535), "thousand") == D("462489.3535")
    assert to_crore(D(5), "crore") == D(5)
    with pytest.raises(ValueError):
        to_crore(D(1), "furlong")


@pytest.mark.parametrize("caption,unit", [
    ("(₹ in lakhs)", "lakh"), ("(Rs. in Lacs)", "lakh"), ("₹ crore", "crore"), ("(000s omitted)", "thousand"),
    ("(` in ‘000)", "thousand"), ("(₹ in millions)", "million"), ("Particulars", None)])
def test_unit_captions(caption, unit):
    assert detect_unit(caption) == unit


def test_currency():
    assert detect_currency("(US$ in millions)", "million") == "USD"
    assert detect_currency("(₹ in millions)", "million") == "INR"
    assert detect_currency("in millions", "million") is None


def test_indian_grouping():
    assert indian_group(D(162990)) == "1,62,990"
    assert indian_group(D(-12345678)) == "-1,23,45,678"
    assert indian_group(D(999)) == "999"
    assert format_value(D("64.5"), "per_share") == "₹64.50 per share"
    assert format_value(D(-1946), "crore") == "-₹1,946 crore"
    assert format_value(None, "crore") == "Not reported"


def test_growth():
    result = growth(D(162990), D(153670), "crore")
    assert round_percent(result.result) == D("6.06") and result.text == "+6.06%"
    assert "153" not in result.formula and "₹1,53,670 crore" in result.inputs.values()


@pytest.mark.parametrize("previous,word", [(D(0), "zero"), (D(-5), "negative")])
def test_growth_from_zero_or_negative_has_no_percentage(previous, word):
    result = growth(D(10), previous, "crore")
    assert result.result is None and word in result.reason_unavailable and "crore" in result.text


def test_missing_values_stop_calculations():
    assert growth(None, D(1), "crore").result is None
    assert add_up("total", {"a": D(1), "b": None}).result is None
    assert net_margin(D(1), D(0)).result is None
    assert net_margin(D(300), D(1200)).text == "25.00%"


def test_fiscal_years():
    assert fiscal_year_of(date(2025, 3, 31), 12) == 2025
    assert fiscal_year_of(date(2024, 12, 31), 3) == 2025
    assert fiscal_year_of(date(2022, 12, 31), 12) == 2022
    assert fiscal_year_of(None, 12) is None


@pytest.mark.parametrize("text", ["=1+1", "+SUM(A1)", "-2+3", "@cmd", "\t=1", "\r=1", " =1"])
def test_formula_injection_is_blocked(text):
    assert safe_cell(text) == "'" + text


@pytest.mark.parametrize("text", ["-1946", "(1,946)", "Infosys", "-12.5", ""])
def test_ordinary_cells_are_unchanged(text):
    assert safe_cell(text) == text
