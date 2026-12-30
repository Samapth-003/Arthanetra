# Evaluation

Measured on 26, 27 and 28 December 2026. The first part is about version 2, with quarterly
results. The parts after it are about annual reports, answers and sentiment.

## The short version

- **Quarterly results:** the app reads 158 filings of 90 companies. In the latest filing of each
  company, 98% of the main figures passed every check. In the 66 earlier ones it is 96%.
- The four quarters of 2025-26 add up to the annual report in 168 of 171 cases. In the other
  three, the company changed its earlier figures after a merger or a demerger, or the
  difference is about 2%.
- These are not unseen scores. The reader was improved with these filings open.
- On 42 annual reports it had never seen, the app found 78% of the main figures. After fixes it
  finds 95% in 89 reports.
- The sentiment model is right for 80% of Indian headlines and 78% of report sentences
  that it had never seen.

## Quarterly results

| | Filings | Main figures that passed |
|---|---|---|
| Latest filing of each company | 90 | 3,677 of 3,754 (98%) |
| Earlier filings | 66 | 2,184 of 2,286 (96%) |

Two older filings of TCS are in the app too, but not in this table. The main figures are
revenue, profit before tax, net profit and earnings per share. For a bank they are total
income, net profit and earnings per share. Each is counted for every period in the filing,
for the group and for the company alone.

**What "passed" means.** The app checks every figure against others before it shows it:

1. This quarter and the quarter before must make up the half year.
2. Revenue and other income must make up total income.
3. Profit divided by earnings per share is the number of shares, which must stay about the same.
4. The full-year column must agree with the annual report.
5. A quarter's revenue must be a sensible part of a year's revenue.

**An independent check.** Two comparisons use figures from different documents:

| Comparison | Agree |
|---|---|
| Four quarters of 2025-26 against the annual report | 168 of 171 |
| Full-year figures printed in the filings against the annual reports (within 1%) | 1,051 of 1,068 |

The three that do not add up are JSW Steel and Tata Motors Passenger Vehicles, each for the
company alone (a merger and a demerger), and Sagility (2.2%). Most of the 17 other differences
are earlier years that the company restated, or another definition of revenue or tax.

**What this work found:**

- About 20 of the documents that a search gave were from another company of the same group, or
  were presentations and newspaper pages. Two of them looked right in every way except the numbers. The app now refuses a
  filing whose yearly figures are far from the annual report of the company.
- A scan can lose the first digit or the decimal point. The app read Eternal's 17,292 as 7,292. The
  annual report and the other three quarters show the right number, so it is worked out from them.
- A filing can print the same figures three times, once in a short table for newspapers. For
  L&T Finance the app first took a profit from the short table, which it had read wrongly. It
  now prefers the fullest table. This was found by letting the app fetch the same filing again
  and comparing the two readings.
- Banks print profit before and after the minority shareholders' part. The app takes the same line
  as the annual report.

**Fetching by itself.** On a fresh installation, the filing of L&T Finance was removed and then
fetched again the way new results are. It took two minutes with OCR, and every figure of
the main table came out the same.

**Every comparison, one by one.** On 28 December the app built all 1,768 comparisons that its
pages can show, for every company, period and choice. None gave an error. The unusual values were
then looked at. About 40 costs, taxes and provisions in 17 filings were wrong, such as Canara Bank's
interest paid of ₹21 crore, or a depreciation with a lost decimal point. Revenue and net profit had
no such fault. A new check, `plausible.py`, now corrects these figures or leaves them out.

**The whole path, with a real filing.** On 28 December the Infosys results for July to September were
taken out of a copy of the project. The collecting job then downloaded the filing from BSE, read it
with OCR and saved it in 53 seconds. All 23,295 figures in `data/starter` came out the same as before. The
new results of January 2027 will be the first ones that arrive this way without a rehearsal.

**New annual reports.** On 29 December the reports for 2025-26 of Infosys, HDFC Bank, SBI, Sun Pharma,
Titan and Wipro were taken out of a copy, which then held only their older reports. All six were
read again as new ones, in 24 to 109 seconds each. All 486 figures came out the same as before, and so did
the sentiment, except for one neutral sentence of Titan. The collecting job also did it with HDFC Bank's
real announcement, "Notice of the 32nd Annual General Meeting and Integrated Annual Report for FY 2025-26".

| Given instead of the new annual report | Refused because |
|---|---|
| Infosys: its report for 2023-24 | A later one is stored |
| Infosys: the report of TCS | Infosys is not named |
| HDFC Bank: the report of HDFC Life | The figures do not fit |
| HDFC Bank: its results for March, 32 pages | Too short |
| Infosys and HDFC Bank: a newspaper notice and a letter about the meeting | Too short |
| Infosys: the reports of two companies that are not in the app | Infosys is not named, or too short |

The first version of the check of earlier figures held back eight correct figures, because SBI and Sun
Pharma had restated the year before. So it now allows for restated years. No report of 2026-27 exists yet,
and the wording of the announcements was known from a few examples only. The first real test is in 2027.

**What is still missing:** the group's profit of Inox Wind, because the scan lost two rows.
The quarters that are not in the app are listed in the README.

## Results against the targets

| Measure | Target | First run | Final |
|---|---|---|---|
| Financial cells | 27/30 | 18/30 | 30/30 |
| Evidence in the first three results | 8/10 | 9/10 | 9/10 |
| Supported answers | 17/20 | 18/20 | 20/20 |
| Unsupported questions refused | 5/5 | 5/5 | 5/5 |

"First run" is the frozen code meeting Wipro for the first time. SBI and HDFC Bank
were still being imported in that run, so their 5 cells and 2 answers come from the
final run. The code that reads them did not change their results in between.

The final column was measured again on 27 December with 104 reports of all 91 companies in
the library. Every score stayed the same.

The search row uses keyword and semantic search together, which is the default when
the model is installed.

## The 2025-26 reports of 89 companies

For each report, up to 12 main figures were looked for: revenue, profit, earnings per share,
total assets, equity and operating cash flow, each for two years. Banks and insurers have
their own six. The figures were taken from the group's accounts, or from the company's own
accounts where there is no group.

**Unseen test.** 47 reports were used to improve the app. Then the code was frozen and run on
the other 42, whose reports it had never met.

| 42 unseen reports, 504 figures | Found | Held for review | Missing | Reports with nothing |
|---|---|---|---|---|
| Version of 26 December | 165 (33%) | 22 (4%) | 317 (63%) | 16 |
| **Version of 27 December, frozen** | **394 (78%)** | 44 (9%) | 66 (13%) | 3 |

20 of the 42 reports had all 12 figures.

**Were the found figures right?** They were compared with the numbers that
[screener.in](https://www.screener.in) publishes, which it takes from the companies' filings.
The differences were then looked into, with the reports open. Two figures were wrong: Larsen &
Toubro's profit for both years, taken from a summary in the directors' report. The app now
ignores such summaries. The other differences are matters of definition. For example,
screener.in leaves excise duty out of revenue, and adjusts old earnings per share for bonus
shares. Figures that screener.in does not publish, such as equity, were not checked this way.

**After more fixes**, all 89 reports: 1,012 of 1,068 figures found (95%), 26 held for
review and 30 missing. 73 of the 89 reports have all 12. This is not an unseen score.

**Beyond the main figures.** The app reads about 20 more items, such as borrowings, and these
were checked less closely. Pictures of the app showed that ITC's borrowings of one
year were printed under the wrong year, and that Titan's short-term borrowings were missing,
which made its debt look tiny. Both causes were fixed. All 89 reports were then read again and
compared with the reading before: only ITC had a wrong figure, and 11 companies gained figures
that had been missing. Other faults of this kind may remain.

What is still missing:

- Asian Paints and IRFC do not print revenue as one row. ITC and Angel One do not print
  total equity as one row.
- Canara Bank, Bank of Maharashtra, Indian Oil and Bajaj Auto print some statements as
  scans. These figures wait for your review.
- A few others, such as GAIL's earnings per share and RBL Bank's cash flow, have layouts
  that the app still cannot read.

## The first unseen companies

| Test | Cells | Answers |
|---|---|---|
| Development: Infosys, TCS, HDFC Bank, SBI | 18/18 | 13/13 |
| Wipro, first run, code frozen | **0/12** | 5/7 |
| Wipro, after two fixes | 12/12 | 7/7 |
| Sun Pharma and Titan, first run, code frozen | **21/24** | not tested |
| Sun Pharma and Titan, after more fixes | 24/24 | not tested |

### What went wrong on Wipro

1. The titles say "**Statements** of Profit and Loss". The code expected "Statement".
   The income and cash flow statements were not found at all.
2. The PDF stores the ₹ sign as the letter C: "(C in millions". The balance sheet was
   read correctly, but the app could not confirm the currency and held all 30
   figures for review.

No wrong figure was shown. Both number questions got "I couldn't verify this."

### What went wrong on Sun Pharma and Titan

1. "Profit for the year (VIII-IX)": the row reference was longer than expected.
2. "Profit for the year before non-controlling interests", and
3. "Profit for the year attributable to owners of the parent company": new wording.

Some earlier-year figures were also held for review, because a check did not allow
for liabilities held for sale.

## Keyword and semantic search compared

The same 10 narrative questions. A success means a correct page is in the first
three results.

| Method | Found |
|---|---|
| Keyword (SQLite FTS5) | 10/10 |
| Semantic (MiniLM and FAISS) | 8/10 |
| Both together | 9/10 |

Failures:

| Question | Method | What happened |
|---|---|---|
| When is the final dividend payment date? | Both together | Tax and dividend history pages came first. The answer was still right, because it reads six passages |
| What was the voluntary attrition in IT services? | Semantic | Found general workforce passages, not the 13.7% figure |
| Which company did Wipro Information Technology Netherlands BV acquire? | Semantic | Names of companies are poorly represented by the model |

These questions often use the report's own words, which favours keyword search. Ten
questions are too few to say which method is better in general.

## Optional parts

- **OCR** is now part of the normal installation, because most results filings are scans. The
  section on quarterly results shows how many figures pass the checks. The letters of the
  labels were not scored.
- **Language model.** Qwen2.5-1.5B-Instruct was tried on two questions, as a check that
  it works. One draft was cited, checked and shown. Its accuracy over the full
  question set was not measured: **pending**. The scores above do not use it.

## Sentiment

Neither test set was used for training or for choosing settings. Macro F1 is the average of
the F1 scores of the three classes, so each class counts equally.

| Method | 1,417 Indian headlines | 130 report sentences |
|---|---|---|
| Always "neutral" | 549 (39%), macro F1 0.19 | 93 (72%), macro F1 0.28 |
| Word list, the first version | 918 (65%), macro F1 0.65 | 85 (65%), macro F1 0.55 |
| FinBERT | 66%, macro F1 0.66 | 80 (62%), macro F1 0.67 |
| **Trained model, now the default** | **1,131 (80%), macro F1 0.80** | **102 (78%), macro F1 0.52** |

- The headlines are the test part of
  [SEntFiN](https://huggingface.co/datasets/tasksource/sentfin), labelled by people.
- The report sentences come from 28 of the 2025-26 reports. **Claude labelled them**, not a
  finance expert, and only 10 are negative.
- On report sentences the model beats "always neutral" by only 9 sentences of 130. It misses
  most of the negative ones (F1 0.17). FinBERT finds more of them, but calls many neutral
  sentences positive or negative.
- When the model is unsure and the word list says the opposite, the answer is neutral. The page
  quotes only sentences on which both agree. In four-fold tests on the 446 training sentences,
  84% to 89% of such sentences had the right label, against 77% to 80% of all sentences that
  the model called positive or negative.
- Headlines about two companies are the hardest. "TCS gains 3% as Infosys falls" is wrongly
  negative for TCS.
- The SEntFiN headlines are several years old, so recent topics are missing from the
  training text.

Repeat it with `python scripts/train_sentiment.py`.

## Company types

The type in `data/company_profiles.csv` decides which figures the app looks for. For 88 of
the 91 companies, it was compared with the form of the balance sheet in the company's own
2025-26 report, because the law gives banks, insurers, lenders and other companies different
forms. Infosys and TCS were checked with their earlier reports, and BSE with its own
2025-26 report. No type had to be changed.

## Text beside charts

In 12 reports, a search for typical signs of mixed text found 583 places before the reading
order was changed and 243 after. Most of the 243 are tables and lists of names, not mixed
sentences. The two examples found earlier in HDFC Bank's 2024-25 report, on PDF pages 173 and
204, are now read correctly. Still open the page before you rely on a quote.

## The app on Windows

On 28 December 2026 GitHub Actions followed the README on a clean Windows computer. It installed
version 2, downloaded 120 days of prices, answered a question about ITC, and opened all seven screens
in a browser without an error. The news service was busy, so headlines were not tested there. The
workflow is `.github/workflows/windows-app.yml`, and each run keeps its pictures. On Linux,
`scripts/check_screens.py` opened the same screens without an error.

A person has not used the app on Windows yet.

## Coming events

On 30 December 2026 the app knew 18 coming result dates and 2 coming record dates of dividends, from
BSE's Daily Bulletins of 1 to 29 December.

- A public results calendar listed 15 of the 91 companies on that day. The app had all 15, each with
  the same date, and three more.
- The bulletins of October and November hold no other date that is still to come.
- Lines of moved and cancelled meetings were tested with the wording of real ones. None of the 91
  companies had cancelled a meeting in December.
- The ex-date is worked out. For Tata Consultancy Services it agrees with a public list (Friday 15
  January for a record date on Saturday 16 January).

## Not tested

- The exact `consolidated.pdf` on infosys.com. The site refused the download (status
  403). The same statement was tested in the full annual report filed with BSE: it is
  PDF page 277 there, printed page 304.
- Quarterly results on unseen filings. The next ones come in January 2027, and that will be the
  first real test.
- Labels by a finance expert for sentiment in reports.

## How scoring works

- A cell is correct if a trusted figure has exactly the expected value, year and scope.
  A figure waiting for review counts as wrong.
- An answer is correct if it contains the expected words and cites a correct page. This
  is a simple automatic rule. It does not judge whether extra quoted sentences are
  useful.

## Repeat it

```powershell
python -m arthanetra batch INFY TCS HDFCBANK SBIN WIPRO SUNPHARMA TITAN
python scripts/evaluate.py
```

Results are written to `eval/results.json`. The first Wipro run is kept in
`eval/results-wipro-first-run.json`.
