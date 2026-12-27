"""What each financial metric means, and how its row is recognised.

Each company profile (industrial, bank, nbfc, insurer) has its own metric keys.
A bank's total income is stored as `bank_total_income`, never `total_income`,
so a comparison across incompatible definitions cannot happen by accident.

Row labels are matched in "compact" form: lower case, letters and digits only.
That makes "Revenue from opera ti ons" (a common PDF spacing fault) match too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STATEMENTS = ("profit_loss", "balance_sheet", "cash_flow")


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9%]", "", text.lower())


_OR_LOSS = re.compile(r"\b(profits?|earnings?|income|surplus)\s*/?\s*[(/]\s*(?:loss(?:es)?|deficit)\s*\)?", re.I)
_LOSS_OR = re.compile(r"\(?\bloss(?:es)?\b\s*\)?\s*/\s*\(?\s*(profits?|earnings?|income)\s*\)?", re.I)
_PART = r"(?:[ivxl]{1,6}|[a-z]|\d{1,2})"
_FORMULA = re.compile(
    rf"\s*(?:[(\[]\s*{_PART}(?:\s*[-+–=±/&,]\s*{_PART})*\s*[)\]]\s*[-+–=]?\s*)+$", re.I)
_MONEY_NOTE = re.compile(
    r"[(\[](?![^)\]]*(?:basic|diluted))\s*"
    r"(?:[^()\[\]]{0,50}?(?:₹|`|\brs\b\.?|\binr\b|rupees?)[^()\[\]]{0,40}|[A-Z]|in\s+[A-Z])\s*[)\]]", re.I)
_BOTH_KINDS = re.compile(
    r"[(\[]?\s*(?:from|for)?\s*(?:dis)?continu(?:ing|ed)\s*(?:and|&|/|\+)\s*(?:dis)?continu(?:ing|ed)"
    r"\s*operations?\s*[)\]]?", re.I)
_SEE_NOTE = re.compile(r"\s*[(\[]\s*(?:refer|see)\b[^)\]]*[)\]]?\s*$", re.I)


def plain_label(text: str) -> str:
    """Remove wording that varies between companies but does not change the meaning.

    "Profit / (loss) for the year (V-VI)" becomes "Profit for the year".
    """
    text = _BOTH_KINDS.sub(" ", text)
    text = _LOSS_OR.sub(r"\1 ", _OR_LOSS.sub(r"\1 ", _MONEY_NOTE.sub(" ", text)))
    text = re.sub(r"\(PAT\)", " ", text)
    for _ in range(3):
        text = _SEE_NOTE.sub("", _FORMULA.sub("", text))
    return text


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    profiles: frozenset[str]
    statement: str
    pattern: re.Pattern[str]
    section: re.Pattern[str] | None = None
    not_section: re.Pattern[str] | None = None
    kind: str = "money"  # money | per_share | percent
    description: str = ""


def _m(key, label, profiles, statement, pattern, section=None, not_section=None,
       kind="money", description=""):
    return Metric(
        key, label, frozenset(profiles.split()), statement, re.compile(f"^(?:{pattern})$"),
        re.compile(section) if section else None,
        re.compile(not_section) if not_section else None, kind, description,
    )


IND_AS = "industrial nbfc insurer"
ALL = "industrial nbfc insurer bank"
_NUM = r"(?:[ivx]{1,5}|[a-z]|\d{1,2})?"  # optional row number such as "I" or "1"
_NOT_OCI = r"comprehensive"
# Rows that mention basic or diluted shares but are not the total earnings per share.
_NOT_EPS = r"(?!.*(?:weighted|numberof|excluding|beforeexceptional|adjusted))"
_PART_EPS = (r"weightedaverage|^(?!.*discontinued(?:and)?continuing|.*(?<!dis)continuing(?:and)?discontinued)"
             r".*continu(?:ing|ed)operation")
_REFERENCE = r"(?:[ivx]{1,12}|\d{0,4})?"  # the row's own number, or the rows it adds up
_RESULTS_ONLY = r"(?!)"  # matches nothing

METRICS: list[Metric] = [
    # Profit and loss: companies reporting under Ind AS
    _m("revenue_from_operations", "Revenue from operations", "industrial nbfc", "profit_loss",
       _NUM + r"(?:total)?revenues?fromoperations?(?:net|gross)?",
       description="Income from the company's main business. Excludes other income."),
    _m("other_income", "Other income", IND_AS, "profit_loss", _NUM + r"otherincome(?:net)?",
       description="Interest, dividends and similar income outside the main business."),
    _m("total_income", "Total income", IND_AS, "profit_loss",
       _NUM + r"total(?:income|revenue)(?:i\+ii|iii|12|ab)?",
       description="Revenue from operations plus other income."),
    _m("total_expenses", "Total expenses", IND_AS, "profit_loss",
       _NUM + r"totalexpenses?(?:iv)?", description="All expenses before tax."),
    _m("profit_before_tax", "Profit before tax", IND_AS, "profit_loss",
       _NUM + r"(?:profit|loss|profitloss)beforetax(?:es)?(?:[ivx]{1,12}|\d{0,4})?",
       description="Profit after exceptional items and before tax."),
    _m("profit_for_year", "Profit for the period", IND_AS, "profit_loss",
       _NUM + r"(?:net)?(?:profit|loss|profitloss)(?:(?:aftertax)?forthe(?:year|period|yearperiod|periodyear)"
       r"(?:aftertax)?|aftertax)"
       r"(?:beforenoncontrollinginterests?|fromtotaloperations?)?(?:[ivx]{1,12}|\d{0,4})?",
       description="Total profit after tax, including the minority shareholders' part."),
    _m("profit_attributable_owners", "Profit attributable to owners", IND_AS, "profit_loss",
       r"(?:(?:owners|shareholders|equityholders|equityshareholders)ofthe(?:company|parent|parentcompany"
       r"|holdingcompany)|attributabletoownersofthe(?:company|parent)"
       rf"|{_NUM}profitforthe(?:year|period)attributabletoownersofthe(?:company|parent)(?:company)?[ivx]{{0,12}})",
       section=r"profit.*attributable", not_section=_NOT_OCI,
       description="The part of profit that belongs to the parent company's shareholders."),
    _m("eps_basic", "Earnings per share, basic", ALL, "profit_loss", rf"{_NOT_EPS}.*basic.*",
       section=r"earnings?per|^(?:[a-z]|\d)?eps", not_section=_PART_EPS, kind="per_share",
       description="Profit per share. Kept in rupees, never converted to crore."),
    _m("eps_diluted", "Earnings per share, diluted", ALL, "profit_loss", rf"{_NOT_EPS}.*diluted.*",
       section=r"earnings?per|^(?:[a-z]|\d)?eps", not_section=_PART_EPS, kind="per_share",
       description="Profit per share after counting shares that could still be issued."),
    _m("finance_costs", "Interest cost", "industrial nbfc", "profit_loss",
       _NUM + r"financ(?:e|ing)costs?(?:net)?" + _REFERENCE,
       description="Interest and other costs of borrowing."),
    _m("depreciation", "Depreciation", "industrial nbfc", "profit_loss",
       _NUM + r"depreciation(?:and|depletion|impairment|amorti[sz]ation|expenses?|net)*" + _REFERENCE,
       description="The yearly wear of buildings, machines and software, counted as a cost."),
    _m("tax_expense", "Tax", IND_AS, "profit_loss",
       _NUM + r"(?:total(?:income)?tax(?:expenses?)?|(?:income)?taxexpenses?)(?:net)?" + _REFERENCE,
       description="Income tax for the period."),
    # A row that is read only from quarterly results (extraction/results.py)
    _m("bank_profit_before_tax", "Profit before tax (bank)", "bank", "profit_loss", _RESULTS_ONLY,
       description="Profit after provisions and before tax."),
    # Balance sheet: companies reporting under Ind AS
    _m("total_assets", "Total assets", IND_AS, "balance_sheet", _NUM + r"totalassets",
       description="Everything the company owns or is owed."),
    _m("total_equity", "Total equity", IND_AS, "balance_sheet", _NUM + r"totalequity",
       description="Assets minus liabilities, including non-controlling interests."),
    _m("total_non_current_liabilities", "Total non-current liabilities", IND_AS, "balance_sheet",
       _NUM + r"totalnoncurrentliabilities", description="Obligations due after one year."),
    _m("total_current_liabilities", "Total current liabilities", IND_AS, "balance_sheet",
       _NUM + r"totalcurrentliabilities", description="Obligations due within one year."),
    _m("total_liabilities", "Total liabilities", IND_AS, "balance_sheet",
       _NUM + r"totalliabilities", description="All obligations, where the report prints a total."),
    _m("borrowings_non_current", "Borrowings, non-current", "industrial", "balance_sheet",
       r"(?:longterm)?borrowings", section=r"noncurrentliabilities"),
    _m("borrowings_current", "Borrowings, current", "industrial", "balance_sheet",
       r"(?:shortterm)?borrowings", section=r"^[ivx\d]*currentliabilities"),
    _m("total_equity_and_liabilities", "Total equity and liabilities", IND_AS, "balance_sheet",
       _NUM + r"totalequityandliabilities|totalliabilitiesandequity",
       description="Must equal total assets."),
    # Cash flow: all profiles
    _m("cash_flow_operating", "Cash flow from operating activities", ALL, "cash_flow",
       _NUM + r"netcash(?:flows?)?[a-z]{0,40}operating(?:activit(?:y|ies)[a-z]?)?",
       description="Cash generated by the main business."),
    _m("cash_flow_investing", "Cash flow from investing activities", ALL, "cash_flow",
       _NUM + r"netcash(?:flows?)?[a-z]{0,40}investing(?:activit(?:y|ies)[a-z]?)?",
       description="Cash spent on or received from investments and equipment."),
    _m("cash_flow_financing", "Cash flow from financing activities", ALL, "cash_flow",
       _NUM + r"netcash(?:flows?)?[a-z]{0,40}financing(?:activit(?:y|ies)[a-z]?)?",
       description="Cash from or returned to lenders and shareholders."),
    # Banks: Banking Regulation Act format
    _m("bank_interest_earned", "Interest earned", "bank", "profit_loss",
       _NUM + r"interestearned(?:abcd)?", description="Interest on loans and investments."),
    _m("bank_other_income", "Other income (bank)", "bank", "profit_loss", _NUM + r"otherincome",
       description="Fees, commission and treasury income of a bank."),
    _m("bank_total_income", "Total income (bank)", "bank", "profit_loss", _NUM + r"total(?:income)?(?:12)?",
       section=r"^[ivx]*income$",
       description="Interest earned plus other income. Not comparable with company revenue."),
    _m("bank_interest_expended", "Interest expended", "bank", "profit_loss",
       _NUM + r"interestexpended", description="Interest paid on deposits and borrowings."),
    _m("bank_operating_expenses", "Operating expenses (bank)", "bank", "profit_loss",
       _NUM + r"operatingexpenses(?:iii)?"),
    _m("bank_provisions", "Provisions and contingencies", "bank", "profit_loss",
       _NUM + r"provisionsandcontingencies", description="Money set aside for bad loans and tax."),
    _m("bank_total_expenditure", "Total expenditure (bank)", "bank", "profit_loss",
       r"total(?:expenditure|expenses)?", section=r"^[ivx]*expenditure$",
       description="Interest, operating expenses and provisions together."),
    _m("bank_net_profit", "Net profit (bank)", "bank", "profit_loss",
       _NUM + r"(?:consolidated)?(?:net)?(?:profit|profitloss)forthe(?:year|period)"
       r"(?:beforeadjustmentfor(?:share|minorit).*|before(?:deducting)?(?:minorit(?:y|ies)(?:interests?)?)?)?",
       description="Net profit under bank accounting rules."),
    _m("bank_net_profit_group", "Net profit attributable to the group", "bank", "profit_loss",
       r"(?:consolidated)?(?:net)?profit(?:forthe(?:year|period))?(?:forthe|attributabletothe)(?:group|bank)|(?:consolidated)?netprofitfortheyearattributable",
       description="Consolidated bank profit after associates and minority interest."),
    _m("bank_deposits", "Deposits", "bank", "balance_sheet", _NUM + r"deposits"),
    _m("bank_borrowings", "Borrowings (bank)", "bank", "balance_sheet", _NUM + r"borrowings"),
    _m("bank_advances", "Advances", "bank", "balance_sheet", _NUM + r"advances",
       description="Loans given by the bank."),
    _m("bank_total_liabilities", "Total capital and liabilities", "bank", "balance_sheet", r"total",
       section=r"capitalandliabilities", description="Must equal the bank's total assets."),
    _m("bank_total_assets", "Total assets (bank)", "bank", "balance_sheet", r"total(?:assets)?",
       section=r"^assets$"),
    # Bank disclosures found in ratio tables and notes
    _m("bank_net_interest_income", "Net interest income", "bank", "disclosure",
       r"netinterestincome(?:nii)?", description="Interest earned minus interest expended."),
    _m("bank_gross_npa_pct", "Gross NPA ratio", "bank", "disclosure",
       r"(?:%of)?gross(?:npas?|nonperformingassets)(?:%|ratio|togrossadvances)+\d?",
       kind="percent", description="Share of loans not being repaid, before provisions."),
    _m("bank_net_npa_pct", "Net NPA ratio", "bank", "disclosure",
       r"(?:%of)?net(?:npas?|nonperformingassets)\d?(?:%|ratio|tonetadvances)+\d?",
       kind="percent", description="Share of loans not being repaid, after provisions."),
    # Insurers: shareholder and policyholder accounts differ from company statements
    _m("insurer_gross_premium", "Gross premium", "insurer", "revenue_account",
       _NUM + r"(?:gross)?premiums?", section=r"premiums?earned",
       description="Premium before reinsurance. Not comparable with company revenue."),
    _m("insurer_policy_liabilities", "Policy liabilities", "insurer", "balance_sheet",
       _NUM + r"policyliabilities", description="Money set aside to pay future claims."),
    _m("insurer_total_sources", "Total sources of funds", "insurer", "balance_sheet", r"total",
       section=r"^sourcesoffunds$", description="Must equal the total application of funds."),
    _m("insurer_total_funds", "Total funds (insurer)", "insurer", "balance_sheet", r"total",
       section=r"^applicationoffunds$",
       description="All funds of shareholders and policyholders. Used in place of total assets."),
]

BY_KEY = {m.key: m for m in METRICS}

# Derived in Python from reported figures; always labelled as calculated.
CALCULATED = {
    "net_margin": "Net margin",
    "total_liabilities_calculated": "Total liabilities (calculated)",
    "total_borrowings_calculated": "Total borrowings (calculated)",
    "bank_nii_calculated": "Net interest income (calculated)",
}

SYNONYMS: list[tuple[str, dict[str, str]]] = [
    # phrase -> metric key per profile. Longest phrases are tried first.
    ("revenue from operations", {"*": "revenue_from_operations"}),
    ("operating revenue", {"*": "revenue_from_operations"}),
    ("total income", {"*": "total_income", "bank": "bank_total_income"}),
    ("other income", {"*": "other_income", "bank": "bank_other_income"}),
    ("total expenses", {"*": "total_expenses", "bank": "bank_total_expenditure"}),
    ("total expenditure", {"*": "total_expenses", "bank": "bank_total_expenditure"}),
    ("expenses", {"*": "total_expenses", "bank": "bank_total_expenditure"}),
    ("operating expenses", {"bank": "bank_operating_expenses"}),
    ("profit before tax", {"*": "profit_before_tax"}),
    ("pbt", {"*": "profit_before_tax"}),
    ("profit attributable to owners", {"*": "profit_attributable_owners"}),
    ("profit attributable to shareholders", {"*": "profit_attributable_owners"}),
    ("attributable profit", {"*": "profit_attributable_owners"}),
    ("profit after tax", {"*": "profit_for_year", "bank": "bank_net_profit"}),
    ("profit for the year", {"*": "profit_for_year", "bank": "bank_net_profit"}),
    ("net profit", {"*": "profit_for_year", "bank": "bank_net_profit"}),
    ("pat", {"*": "profit_for_year", "bank": "bank_net_profit"}),
    ("profit", {"*": "profit_for_year", "bank": "bank_net_profit"}),
    ("revenue", {"*": "revenue_from_operations"}),
    ("sales", {"*": "revenue_from_operations"}),
    ("turnover", {"*": "revenue_from_operations"}),
    ("diluted eps", {"*": "eps_diluted"}),
    ("diluted earnings per share", {"*": "eps_diluted"}),
    ("basic eps", {"*": "eps_basic"}),
    ("earnings per share", {"*": "eps_basic"}),
    ("eps", {"*": "eps_basic"}),
    ("total assets", {"*": "total_assets", "bank": "bank_total_assets", "insurer": "insurer_total_funds"}),
    ("assets", {"*": "total_assets", "bank": "bank_total_assets", "insurer": "insurer_total_funds"}),
    ("total liabilities", {"*": "total_liabilities"}),
    ("current liabilities", {"*": "total_current_liabilities"}),
    ("non-current liabilities", {"*": "total_non_current_liabilities"}),
    ("liabilities", {"*": "total_liabilities"}),
    ("total equity", {"*": "total_equity"}),
    ("net worth", {"*": "total_equity"}),
    ("borrowings", {"*": "total_borrowings_calculated", "bank": "bank_borrowings"}),
    ("operating cash flow", {"*": "cash_flow_operating"}),
    ("cash flow from operating", {"*": "cash_flow_operating"}),
    ("cash flow from operations", {"*": "cash_flow_operating"}),
    ("cash generated by operating", {"*": "cash_flow_operating"}),
    ("investing cash flow", {"*": "cash_flow_investing"}),
    ("cash flow from investing", {"*": "cash_flow_investing"}),
    ("financing cash flow", {"*": "cash_flow_financing"}),
    ("cash flow from financing", {"*": "cash_flow_financing"}),
    ("net margin", {"*": "net_margin"}),
    ("profit margin", {"*": "net_margin"}),
    ("net interest income", {"bank": "bank_net_interest_income"}),
    ("nii", {"bank": "bank_net_interest_income"}),
    ("interest earned", {"bank": "bank_interest_earned"}),
    ("interest expended", {"bank": "bank_interest_expended"}),
    ("gross npa", {"bank": "bank_gross_npa_pct"}),
    ("net npa", {"bank": "bank_net_npa_pct"}),
    ("deposits", {"bank": "bank_deposits"}),
    ("advances", {"bank": "bank_advances"}),
    ("gross premium", {"insurer": "insurer_gross_premium"}),
    ("premium", {"insurer": "insurer_gross_premium"}),
    ("policy liabilities", {"insurer": "insurer_policy_liabilities"}),
    ("provisions and contingencies", {"bank": "bank_provisions"}),
]


def metrics_for(profile: str) -> list[Metric]:
    return [m for m in METRICS if profile in m.profiles]


def metric_label(key: str) -> str:
    return BY_KEY[key].label if key in BY_KEY else CALCULATED.get(key, key)


def find_metric(question: str, profile: str) -> str | None:
    """Metric key named in a question, or None. Longest phrase wins."""
    q = question.lower()
    for phrase, keys in sorted(SYNONYMS, key=lambda s: -len(s[0])):
        if re.search(rf"\b{re.escape(phrase)}\b", q):
            key = keys.get(profile, keys.get("*"))
            if key:
                return key
    return None
