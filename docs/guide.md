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

### Why reading reports is hard
The law fixes what a balance sheet contains, but not how it is printed. Reading the
2025-26 reports of 89 companies needed many more rules. Some examples:

| Report | What was unusual |
|---|---|
| Bharti Airtel | Balance sheet and profit and loss account side by side on one page |
| BHEL | Parts and totals in two columns under one date |
| Tata Motors | Total equity is printed as a number with no label |
| Union Bank | Amounts written with spaces: 126371 19 93 |
| Bank of Baroda | Hindi and English in the same row |
| Eicher Motors | A joint venture's full statements are printed later in the same report |
| NHPC | About 13,000 decorative shapes on a page, which looked like a scan and took ten seconds to read |

Each one has a small test in `tests/test_layouts.py`. Read that file next to
`statements.py`: every test shows a layout, and the rule that reads it.

A number without a label is accepted only if the rows above add up to it exactly. This is
the same idea as the accounting checks: arithmetic can prove what a row is.

### Two columns of text, and charts
`reading_order()` in `retrieval/chunk.py` splits a page into columns by looking for empty
vertical strips, then splits each part again. A chart beside a paragraph is found by its
lines: rows of a table are level with their labels, but labels in a chart have their own
spacing.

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

- **Trained model** (the default). Logistic regression, trained by
  `scripts/train_sentiment.py` on 11,412 labelled headlines from Indian business news
  ([SEntFiN](https://huggingface.co/datasets/tasksource/sentfin)) and 446 sentences from
  Indian annual reports.
- **Word list** counts good and bad finance words. It was the first version.
- **FinBERT** is a BERT neural network trained on financial text, mostly American.

**How the trained model works.** `features()` turns a sentence into a set of words and pairs
of words. Each one has three weights, learned from the examples: one for each class. The
weights are added, and the class with the largest sum wins. The weights are in
`sentiment_model.json`, so you can open the file and see what it learned.

Three details matter:

- **The company's name is replaced by "coname".** Otherwise the model would learn that
  some companies usually have good news, which is not sentiment.
- **Report sentences count eight times.** There are 25 times fewer of them than headlines,
  and they are written differently.
- **Two methods must agree before a sentence is quoted.** On the first try, Infosys's "most
  positive sentences" included "the operating margin has dropped by 0.8%". Headlines say
  "drops", so the model had never learned "dropped". The word list knows it. Showing only the
  sentences on which both methods agree removed such mistakes. Combining models that make
  different mistakes is called an **ensemble**.

**Results on text that was never used for training:**

| Method | 1,417 Indian headlines | 130 report sentences |
|---|---|---|
| Always answer "neutral" | 39%, macro F1 0.19 | 72%, macro F1 0.28 |
| Word list | 65%, macro F1 0.65 | 65%, macro F1 0.55 |
| FinBERT | 66%, macro F1 0.66 | 62%, macro F1 0.67 |
| **Trained model** | **80%, macro F1 0.80** | **78%, macro F1 0.52** |

Look at the second column. Most report sentences are neutral, so a program that does nothing
useful already gets 72%. This is why **accuracy alone misleads when classes are unbalanced**.
Macro F1 counts each class equally, and there FinBERT wins, because it finds more of the few
negative sentences. The trained model is the default because it is far better on headlines
and calls fewer neutral sentences positive.

This also shows **domain shift**: a model does best on the kind of text it was trained on.
FinBERT is a much larger model, but it learned from different text.

The 130 test sentences and the 446 training sentences were labelled by Claude, not by a
finance expert, and 130 is a small sample. Treat the second column as approximate.

**Try it:** label 50 sentences in `eval/report_sentences.csv` yourself without looking at the
labels, and count how often you agree. Then add your
own training sentences and run `python scripts/train_sentiment.py --train`.

---

## Common changes

| I want to | Change |
|---|---|
| Add a report | A row in `data/source_manifest.csv`, or use Report library |
| Add a metric | An entry in `METRICS` in `metrics.py`, a phrase in `SYNONYMS`, and a test |
| Fix a row label that is not found | The pattern of that metric in `metrics.py` |
| Change the company list | `data/companies.csv`, `data/company_profiles.csv`, and the catalogue test. The test fails on purpose, so the list cannot change by accident |
| Allow another download site | `ARTHANETRA_APPROVED_HOSTS` in `.env` |
| Teach the sentiment model | Rows in `eval/report_sentences_train.csv`, then `python scripts/train_sentiment.py --train` |
| Fix a layout that is not read | A test in `tests/test_layouts.py` first, then the rule in `statements.py` |
| Use another language model | `ARTHANETRA_LLM_MODEL`, or a new class with a `write()` method in `llm.py` |
| Change how strict answers are | The `support` limits in `answer_text()` in `qa.py`. Run the evaluation before and after |

After any change, run `python -m pytest` and `python -m ruff check .`

If you change how PDFs are read, run `python -m arthanetra reread`, because stored figures
are not recalculated by themselves.
