# Evaluation

First measured on 26 December 2026 with 15 real reports from 7 companies, and again on
27 December 2026 after the 2025-26 annual reports of 89 companies were read. The
expected answers for the project targets are in `eval/cells.csv` and `eval/questions.csv`.
They were read from the PDFs with a separate tool (`pdftotext`), not with this app.

## The short version

- After fixes, the app meets every target in the project brief.
- **On 42 reports it had never seen, it found 78% of the main figures**, held 9% for
  review and missed 13%. The version of 26 December found 33% in the same reports.
- Two of those 394 figures were wrong. Both came from one report.
- After fixes for what those reports showed, it finds 95% in all 89 reports. That is not
  an unseen score, because the fixes were made with these reports open.
- The sentiment model is right for 80% of Indian headlines and 78% of report sentences
  that it had never seen.
- Keyword search did slightly better than semantic search on these questions.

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

- **OCR.** The two scanned TCS quarterly results gave 103 figures that wait for review.
  In the first of them, 35 of 78 figures passed the checks automatically. OCR
  accuracy was not scored against expected values: **pending**.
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

On 27 December 2026 GitHub Actions followed the README on a clean Windows computer. It installed
the app, imported four real reports of ITC and HDFC Bank, answered a question, downloaded
120 days of prices, and opened all eight screens in a browser without an error. The news service
was busy each time, so headlines were not tested on Windows. The workflow is
`.github/workflows/windows-app.yml`, and each run keeps its pictures.

A person has not used the app on Windows yet.

## Not tested

- The exact `consolidated.pdf` on infosys.com. The site refused the download (status
  403). The same statement was tested in the full annual report filed with BSE: it is
  PDF page 277 there, printed page 304.
- Quarterly and yearly results statements, except three from TCS.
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
