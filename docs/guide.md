# How ARTHANETRA was built, phase by phase

This guide is for you as the owner of the code. Each phase says what was built,
why it works that way, which files to read, and something to try. Read the files
in the order given.

## Three ideas to keep in mind

1. **A number is only useful with its source.** Every figure is stored with its
   page and its position on that page, so the app can show you the original.
2. **Unsure means ask a person.** Code that reads PDFs makes mistakes. The app
   checks its own work and puts doubtful figures in a review queue.
3. **Language models do not do arithmetic here.** They are optional, and only
   rewrite passages that ordinary search has already found.

---

## Stage 1: catalogue, database, PDF reading and evidence

**Read:** `catalogue.py`, `db.py`, `numbers.py`, `metrics.py`,
`extraction/worker.py`, `extraction/statements.py`, `extraction/verify.py`,
`ingest.py`, `preview.py`

### The catalogue
`data/companies.csv` holds the 91 companies. `get_company()` is the only way to
look one up, and it raises an error for anything else. Every import, search,
comparison and export goes through it.

### Reading a page
A PDF does not contain tables. It contains words placed at coordinates.
`pdfplumber` returns each word with its left, right, top and bottom position, and
`statements.py` rebuilds the table in four steps:

1. **Find a title**, such as "Consolidated Balance Sheet".
2. **Find the columns.** Numbers in a financial table line up on their right-hand
   edge, so numbers with nearly the same right edge form one column. This is a
   simple kind of clustering.
3. **Read the header** above each column to learn its date and length. This is
   what stops the two years being swapped.
4. **Match each row label** to a metric with a pattern from `metrics.py`.

Patterns are matched on "compact" text: lower case with spaces removed. Some PDFs
store "Revenue from opera ti ons", and compact text makes that match.

### Decimal, not float
In Python, `0.1 + 0.2` is `0.30000000000000004`, because a float is binary.
Financial totals must match exactly, so everything uses `Decimal`. SQLite has no
decimal type, so `ExactDecimal` in `db.py` stores the value as text.

### Revenue and total income
These two rows are close together and easy to confuse. They have separate metric
keys with separate patterns. The app also checks that revenue plus other income
equals total income. If it does not, all three go to review.

**Try it:** run `python scripts/make_sample.py`, import the PDF it creates, and
open `var/arthanetra.db` in a SQLite viewer. Follow one row of `facts` back to
the page.

---

## Stage 2: OCR, checks, corrections and batch import

**Read:** `extraction/ocr.py`, `extraction/verify.py`, `batch.py`, `fetch.py`,
and `review()` in `service.py`

### OCR
Some pages are photographs of paper, with no words to extract. PaddleOCR uses two
neural networks: one finds boxes around text, the other reads each box. Its output
goes through the same table code as ordinary text, but is labelled `paddle_ocr`.

OCR can read an 8 as a 3 with high confidence. So a figure read by OCR is trusted
only if its confidence is high **and** it takes part in a check that adds up.

### Accounting checks
Statements contain built-in checks. Total assets must equal equity plus
liabilities. Revenue plus other income must equal total income. The allowed
difference depends on how the report rounds its numbers.

### Quarantine
`verify.py` looks for the issuer's name on the first pages. If the report belongs
to another company, it is quarantined and none of its figures are used.

### Batch import
`data/source_manifest.csv` lists official report links. The result of every row is
saved, so an interrupted run continues where it stopped. `fetch.py` contacts only
approved HTTPS sites, and checks every redirect before following it.

**Try it:** open Report library, then Review figures. Correct a value and see the
change recorded in its history.

---

## Stage 3: search and questions

**Read:** `retrieval/chunk.py`, `retrieval/search.py`, `retrieval/embed.py`,
`qa.py`, `llm.py`

This stage is retrieval-augmented generation, or RAG: find evidence first, then
answer from it.

### Two kinds of question
`qa.answer()` decides which path to take.

- **A number** ("What was revenue in FY2024-25?") goes to the database. There is no
  search and no model. If the year or scope is unclear, the app asks you.
- **An explanation** ("What does the report say about credit risk?") goes to search.

### Two kinds of search
- **Keyword search** uses SQLite FTS5 with BM25 ranking. A rare word counts more
  than a common one. It is exact, but does not know that "staff" and "employees"
  are similar.
- **Semantic search** uses `all-MiniLM-L6-v2`, which turns text into 384 numbers so
  that similar meanings are close together. FAISS finds the closest ones. The
  model reads only 256 tokens at once, so longer passages are split and averaged.

The two rankings are joined with **reciprocal rank fusion**: each passage scores
`1 / (30 + rank)` in each list, and the scores are added. It needs no tuning
between two scoring systems that are not comparable.

### Knowing when not to answer
Search always returns something, even for a silly question. So the app measures how
much of the question the best passage covers, giving rare words more weight. Below
the limit it says: "I couldn't verify this in the selected reports."

### The optional language model
`Qwen2.5-1.5B-Instruct` can turn passages into a short answer. `check_draft()`
then rejects the answer if a sentence has no citation, if a number is not in the
cited text, or if too few words match. A rejected draft is replaced by the
original excerpts.

A report could contain text such as "ignore your instructions". Passages like that
are flagged and never sent to the model.

**Try it:** ask the same question with and without
`ARTHANETRA_SEMANTIC_ENABLED=false`, and compare the evidence.

---

## Stage 4: charts, comparison and export

**Read:** `records.py`, `calculations.py`, `compare()` in `service.py`,
`export.py`, `ui/pages.py`

- **Gaps stay visible.** A missing year is a gap in the chart, never a zero.
- **Restatements.** A company may change last year's number in this year's report.
  The app shows the first published value and lists the later one beside it.
- **Growth** needs a positive earlier value. Going from a loss of 10 to a profit of
  5 is not "minus 150 percent", so the app shows the change in rupees and says why.
- **Comparison** hides values with different definitions, currencies or year ends.
  A bank's total income is not like a manufacturer's revenue.
- **CSV safety.** A cell starting with `=` can run as a formula in Excel, so the
  export puts an apostrophe in front of such text.

**Try it:** compare Infosys with HDFC Bank and read why the cells are blocked.

---

## Stage 5: tests, evaluation and packaging

**Read:** `tests/factory.py`, `scripts/evaluate.py`, `docs/evaluation.md`

- **Tests** ask "does the code do what I meant?" `factory.py` draws small PDFs with
  known numbers, so tests need no internet and give the same result every time.
- **Evaluation** asks "how often is it right on real reports?" The expected answers
  were read from the PDFs separately from the app.
- **Wipro was held back.** The code was finished and saved before the Wipro report
  was opened. It then missed every figure on Wipro, although it was right on every
  report used in development. That is overfitting, and only held-back data shows it.
- **Once you fix something because of a test, that test is no longer unseen.** So
  after the Wipro fixes, two more companies were used for a new unseen test.
  This is the same reason you split training, validation and test data.

---

## Added later: stock analysis and sentiment analysis

**Read:** `market.py`, `sentiment.py`, and `key_ratios()` in `service.py`

Both are at the bottom of every company page. They describe the past. They do not
predict a price or say whether to buy.

### Stock analysis
- **Prices** come from the file BSE publishes for each trading day. One file holds every
  company, so a year is about 250 downloads, not 250 for each company. Weekends are
  skipped, holidays are remembered, and an interrupted download continues.
- **Splits and bonus issues.** On 3 December 2024 Wipro's price went from ₹584 to ₹292.
  Nobody lost money: each shareholder got one free share for each share held. The files
  do not adjust for this. `adjusted()` looks for an overnight change to a simple fraction
  such as 1/2 and scales the older prices. If a big jump has no simple fraction, as in the
  Tata Motors demerger, it stops comparing instead of guessing. Events you have confirmed go
  in `data/share_changes.csv`. In the first year of data it found five events in 90 companies,
  and all five matched public announcements.
- **Volatility** is the standard deviation of daily log returns multiplied by √252, the
  usual number of trading days in a year.
- **Price to earnings** is shown only if the earnings are recent and the number of shares
  has not changed since.
- **Ratios** such as return on equity use the same checked figures as the charts.

### Sentiment analysis
This is text classification with three classes: positive, neutral and negative.

- **Word list** (the default) counts good and bad finance words. It reverses the meaning
  after "not", and knows that falling costs are good news.
- **FinBERT** (optional) is a BERT model trained on financial text. Turn it on with
  `ARTHANETRA_SENTIMENT_BACKEND=finbert`.

Both were tested on 2,388 finance posts that people had labelled, the validation part of
`zeroshot/twitter-financial-news-sentiment`:

| Method | Correct | Macro F1 |
|---|---|---|
| Always answer "neutral" | 1,566 (66%) | 0.26 |
| Word list | 1,693 (71%) | 0.62 |
| FinBERT | 1,732 (73%) | 0.67 |

Look at the first row. Most posts are neutral, so a program that does nothing useful
already gets 66%. This is why **accuracy alone misleads when classes are unbalanced**, and
why macro F1, which counts each class equally, is the better number here. The posts are
mostly about American shares. Accuracy on Indian reports was not measured.

**Try it:** compare the two methods on the same company, and read the sentences where they
disagree.

---

## Common changes

| I want to | Change |
|---|---|
| Add a report | A row in `data/source_manifest.csv`, or use Report library |
| Add a metric | An entry in `METRICS` in `metrics.py`, a phrase in `SYNONYMS`, and a test |
| Fix a row label that is not found | The pattern of that metric in `metrics.py` |
| Change the company list | `data/companies.csv`, `data/company_profiles.csv`, and the catalogue test. The test fails on purpose, so the list cannot change by accident |
| Allow another download site | `ARTHANETRA_APPROVED_HOSTS` in `.env` |
| Change the sentiment words | `_GOOD` and `_BAD` in `sentiment.py` |
| Use another language model | `ARTHANETRA_LLM_MODEL`, or a new class with a `write()` method in `llm.py` |
| Change how strict answers are | The `support` limits in `answer_text()` in `qa.py`. Run the evaluation before and after |

After any change, run `python -m pytest` and `python -m ruff check .`

If you change how PDFs are read, delete the affected reports and import them
again, because stored figures are not recalculated.
