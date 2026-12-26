# Evaluation

Measured on 26 December 2026 with 15 real reports from 7 companies. The expected
answers are in `eval/cells.csv` and `eval/questions.csv`. They were read from the
PDFs with a separate tool (`pdftotext`), not with this app.

## The short version

- After fixes, the app meets every target in the project brief.
- **Before those fixes, it missed all 12 figures of the unseen company, Wipro.** The
  final score on Wipro is therefore not an unseen score.
- A second unseen test on two more companies gave 21 of 24 figures. The 3 others
  were missing, not wrong.
- Keyword search did slightly better than semantic search on these questions.
- The figures and questions were measured again after text in side-by-side columns was
  fixed. All scores stayed the same. One scanned TCS report was left out of that second
  run. No test figure or question uses it.
- The samples are small. Expect new report layouts to have gaps.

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

The search row uses keyword and semantic search together, which is the default when
the model is installed.

## Development and unseen companies

| Test | Cells | Answers |
|---|---|---|
| Development: Infosys, TCS, HDFC Bank, SBI | 18/18 | 13/13 |
| Wipro, first run, code frozen | **0/12** | 5/7 |
| Wipro, after two fixes | 12/12 | 7/7 |
| Sun Pharma and Titan, first run, code frozen | **21/24** | not tested |
| Sun Pharma and Titan, after more fixes | 24/24 | not tested |

The bold rows are the fairest guide to a report the app has never seen.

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

## Known fault

- Where a chart sits beside a paragraph, their words can still be mixed in one passage.
  HDFC Bank's FY2024-25 report has an example on PDF page 204. Open the page before you
  rely on a quote.

## Not tested

- The exact `consolidated.pdf` on infosys.com. The site refused the download (status
  403). The same statement was tested in the full annual report filed with BSE: it is
  PDF page 277 there, printed page 304.
- Insurers and non-bank lenders on real reports.
- The app window on Windows. The automated tests pass on Windows and Linux in GitHub
  Actions, but real reports and the screens were tried only on Linux.
- Sentiment on Indian reports or news. See the guide for its accuracy on labelled finance
  posts.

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
