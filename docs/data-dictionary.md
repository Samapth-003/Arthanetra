# Data dictionary

The database is one SQLite file, `var/arthanetra.db`. The tables are defined in
`arthanetra/db.py`. Money is stored as text holding an exact decimal, because
SQLite's own number type would round it.

## companies

| Column | Meaning |
|---|---|
| id | Stable internal number |
| symbol | Unique symbol, exactly as in `data/companies.csv` |
| name | Company name, exactly as in `data/companies.csv` |
| profile | `industrial`, `bank`, `nbfc` or `insurer`. Decides which metrics apply. From `data/company_profiles.csv`, where `checked_in` names the report that it was checked against |

## reports

| Column | Meaning |
|---|---|
| id, company_id | Report number, and the company it was imported for |
| title | Name shown in the app |
| filing_type | `annual_report`, `annual_results` or `quarterly_results` |
| fiscal_year | The year the fiscal year ends in. 2025 means FY2024-25 |
| period_end, published_on | Dates, empty if unknown |
| reporting_standard | `Ind AS`, `Indian GAAP (banking)`, `IFRS` or `Not stated` |
| source_url, source_file | Where the PDF came from |
| checksum | SHA-256 of the file. Stops the same file being imported twice |
| page_count, imported_at | Size and import time |
| status | `ready`, `needs_review`, `quarantined` or `failed` |
| status_note | Reason for the status |
| is_synthetic | True for the made-up sample report. Never counted as coverage |
| supersedes_id, superseded | Link between a corrected edition and the old one |
| ocr_pages, unread_pages | Pages read by OCR, and pages that could not be read |

## facts

One row is one cell of a financial statement.

| Column | Meaning |
|---|---|
| metric_key | Name from the metric list below |
| row_label, heading | Row label and section heading, as printed |
| statement | `profit_loss`, `balance_sheet`, `cash_flow` or `disclosure` |
| scope | `consolidated` (whole group), `standalone` (parent company) or `unknown` |
| scope_basis | Whether the page states the scope or it was worked out |
| period_end | Last day of the period |
| months | 12 for a year, 3 for a quarter, 6 and 9 for the year so far, 0 for a balance on one date |
| fiscal_year | As in `reports` |
| currency, original_unit | As printed, for example INR and `million` |
| raw_text, raw_value | The cell exactly as printed, and as a number |
| value, unit | The value in `crore`, `per_share` or `percent`. Empty means the cell is a dash |
| page_index | PDF page, counting from 1 |
| printed_page | Page number printed on the page, which is often different |
| x0, y0, x1, y1, label_x0 | Position of the cell and of its label on the page |
| method | `direct_text`, `embedded_ocr` (text layer of a scan) or `ocr` |
| confidence | OCR confidence. 1 for direct text |
| is_comparative | True for an earlier period printed beside the main one |
| restated | True if another report shows a different value for the same period |
| review_status | `validated`, `needs_review`, `corrected` or `rejected` |
| review_note | Reason for the review status |

## Other tables

| Table | Meaning |
|---|---|
| fact_history | Every review decision: old value, new value, reason, time |
| passages | Report text split by heading and page, with its position. `suspicious` marks text that looks like an instruction to an AI |
| passages_fts | Full-text index of `passages`, kept in step by triggers |
| embeddings | One 384-number vector for each passage and model |
| answer_cache | Saved language-model drafts, by company |
| prices | Open, high, low, close and volume of each company on each BSE trading day, as published |
| market_days | Which daily price files were read, and which days were holidays |
| events | Coming and past events of a company: `kind` (results, dividend, or a decision about a dividend), day, amount in rupees per share, details, the day it was announced, and its source |
| bulletins | Which Daily Bulletins of BSE were read. An empty address is a holiday |
| headlines | News headlines that name the company: title, site, link and time. Trading tips and crime stories are left out |
| tone_summaries | What the page shows about the tone of an annual report: the counts and the strongest sentences |
| tones | Tone of each report sentence that was classified, with its method (`trained model v2`, `word list` or FinBERT). Deleted with the report |
| batch_items | Result of each row of the last batch import |
| audit_log | Imports, deletions, releases and reviews |

## Unit conversion

| Printed unit | To crore |
|---|---|
| crore | unchanged |
| lakh | ÷ 100 |
| million | ÷ 10 |
| thousand | ÷ 10,000 |
| rupee | ÷ 10,000,000 |

Per-share values and percentages are never converted.

## Calculated values

| Name | Formula |
|---|---|
| Growth | 100 × (current − previous) ÷ previous, only if the previous value is above zero |
| Net margin | 100 × profit for the period ÷ revenue from operations, industrial companies only |
| Total liabilities (calculated) | Non-current liabilities + current liabilities |
| Total borrowings (calculated) | Non-current borrowings + current borrowings |
| Net interest income (calculated) | Interest earned − interest expended |

## Files in `data/starter`

| File | Meaning |
|---|---|
| reports.csv | One row for each official filing: company, period, link, checksum and number of pages |
| figures.csv | One row for each figure: the first 12 characters of the checksum of its filing, metric, scope, period, months, the printed number and unit, and its page and position |
| tone.json | The tone summary of each annual report |
| events.csv | Result dates and record dates of dividends, each with its source |
| bulletins.csv | The days whose Daily Bulletin was read |

## Metrics

"Quarterly results" in the note means that the row is read only from quarterly filings.

| Key | Name | Company types | Statement | Note |
|---|---|---|---|---|
| revenue_from_operations | Revenue from operations | industrial, nbfc | profit_loss | Income from the company's main business. Excludes other income. |
| other_income | Other income | industrial, insurer, nbfc | profit_loss | Interest, dividends and similar income outside the main business. |
| total_income | Total income | industrial, insurer, nbfc | profit_loss | Revenue from operations plus other income. |
| total_expenses | Total expenses | industrial, insurer, nbfc | profit_loss | All expenses before tax. |
| profit_before_tax | Profit before tax | industrial, insurer, nbfc | profit_loss | Profit after exceptional items and before tax. |
| finance_costs | Interest cost | industrial, nbfc | profit_loss | Interest and other costs of borrowing. Quarterly results. |
| depreciation | Depreciation | industrial, nbfc | profit_loss | The yearly wear of buildings, machines and software. Quarterly results. |
| tax_expense | Tax | industrial, insurer, nbfc | profit_loss | Income tax for the period. Quarterly results. |
| bank_profit_before_tax | Profit before tax (bank) | bank | profit_loss | Profit after provisions and before tax. Quarterly results. |
| profit_for_year | Profit for the period | industrial, insurer, nbfc | profit_loss | Total profit after tax, including the minority shareholders' part. |
| profit_attributable_owners | Profit attributable to owners | industrial, insurer, nbfc | profit_loss | The part of profit that belongs to the parent company's shareholders. |
| eps_basic | Earnings per share, basic | bank, industrial, insurer, nbfc | profit_loss | Profit per share. Kept in rupees, never converted to crore. |
| eps_diluted | Earnings per share, diluted | bank, industrial, insurer, nbfc | profit_loss | Profit per share after counting shares that could still be issued. |
| total_assets | Total assets | industrial, insurer, nbfc | balance_sheet | Everything the company owns or is owed. |
| total_equity | Total equity | industrial, insurer, nbfc | balance_sheet | Assets minus liabilities, including non-controlling interests. |
| total_non_current_liabilities | Total non-current liabilities | industrial, insurer, nbfc | balance_sheet | Obligations due after one year. |
| total_current_liabilities | Total current liabilities | industrial, insurer, nbfc | balance_sheet | Obligations due within one year. |
| total_liabilities | Total liabilities | industrial, insurer, nbfc | balance_sheet | All obligations, where the report prints a total. |
| borrowings_non_current | Borrowings, non-current | industrial | balance_sheet |  |
| borrowings_current | Borrowings, current | industrial | balance_sheet |  |
| total_equity_and_liabilities | Total equity and liabilities | industrial, insurer, nbfc | balance_sheet | Must equal total assets. |
| cash_flow_operating | Cash flow from operating activities | bank, industrial, insurer, nbfc | cash_flow | Cash generated by the main business. |
| cash_flow_investing | Cash flow from investing activities | bank, industrial, insurer, nbfc | cash_flow | Cash spent on or received from investments and equipment. |
| cash_flow_financing | Cash flow from financing activities | bank, industrial, insurer, nbfc | cash_flow | Cash from or returned to lenders and shareholders. |
| bank_interest_earned | Interest earned | bank | profit_loss | Interest on loans and investments. |
| bank_other_income | Other income (bank) | bank | profit_loss | Fees, commission and treasury income of a bank. |
| bank_total_income | Total income (bank) | bank | profit_loss | Interest earned plus other income. Not comparable with company revenue. |
| bank_interest_expended | Interest expended | bank | profit_loss | Interest paid on deposits and borrowings. |
| bank_operating_expenses | Operating expenses (bank) | bank | profit_loss |  |
| bank_provisions | Provisions and contingencies | bank | profit_loss | Money set aside for bad loans and tax. |
| bank_total_expenditure | Total expenditure (bank) | bank | profit_loss | Interest, operating expenses and provisions together. |
| bank_net_profit | Net profit (bank) | bank | profit_loss | Net profit under bank accounting rules. |
| bank_net_profit_group | Net profit attributable to the group | bank | profit_loss | Consolidated bank profit after associates and minority interest. |
| bank_deposits | Deposits | bank | balance_sheet |  |
| bank_borrowings | Borrowings (bank) | bank | balance_sheet |  |
| bank_advances | Advances | bank | balance_sheet | Loans given by the bank. |
| bank_total_liabilities | Total capital and liabilities | bank | balance_sheet | Must equal the bank's total assets. |
| bank_total_assets | Total assets (bank) | bank | balance_sheet |  |
| bank_net_interest_income | Net interest income | bank | disclosure | Interest earned minus interest expended. |
| bank_gross_npa_pct | Gross NPA ratio | bank | disclosure | Share of loans not being repaid, before provisions. |
| bank_net_npa_pct | Net NPA ratio | bank | disclosure | Share of loans not being repaid, after provisions. |
| insurer_gross_premium | Gross premium | insurer | revenue_account | Premium before reinsurance. Not comparable with company revenue. |
| insurer_policy_liabilities | Policy liabilities | insurer | balance_sheet | Money set aside to pay future claims. |
| insurer_total_sources | Total sources of funds | insurer | balance_sheet | Must equal the total application of funds. |
| insurer_total_funds | Total funds (insurer) | insurer | balance_sheet | All funds of shareholders and policyholders. Used in place of total assets. |
