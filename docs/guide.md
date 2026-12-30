# How ARTHANETRA was built, phase by phase

This guide is for you as the owner of the code. Each phase says what was built,
why it works that way, which files to read, and something to try. Read the files
in the order given.

## Three ideas to keep in mind

1. **A number is only useful with its source.** Every figure is stored with its
   page and its position on that page, so the app can show you the original.
2. **Unsure means not shown.** Code that reads PDFs makes mistakes. The app checks
   its own work, and leaves a figure out when a check fails.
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
Some pages are photographs of paper, with no words to extract. RapidOCR uses two
neural networks: one finds boxes around text, the other reads each box. Its output
goes through the same table code as ordinary text, but is labelled `ocr`.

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

**Try it:** set `ARTHANETRA_VAR_DIR` to an empty folder, run `python -m arthanetra batch INFY`, and
watch the app read the original PDFs again.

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

## Stage 4: figures over time

**Read:** `records.py`, `calculations.py`, `ui/pages.py`

- **Gaps stay visible.** A missing year is a gap in the chart, never a zero.
- **Restatements.** A company may change last year's number in this year's report. See
  "like for like" in Version 2 below.
- **Growth** needs a positive earlier value. Going from a loss of 10 to a profit of
  5 is not "minus 150 percent", so the app says "Now a profit".
- **Different kinds of company.** A bank's total income is not like a manufacturer's
  revenue. The profile of a company decides which rows it has.

The first version also had pages to compare companies, export a CSV file, upload PDFs and
review figures. Version 2 removed these pages. Their functions are still in `service.py` and
`export.py`, and the web API still uses them.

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

**Read:** `market.py` and `sentiment.py`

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
- **Price to earnings** is shown only if the earnings are recent and the number of shares
  has not changed since.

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

## Version 2: quarters, changes, and no uploading

**Read:** `extraction/results.py`, `changes.py`, `picture.py`, `feeds.py`, `updates.py`,
`starter.py`, `ui/pages.py`, `tests/test_quarters.py` and `tests/test_annual_updates.py`

Version 1 was built around annual reports, and it could do many things that few people need.
Version 2 answers one question fast: **is this company doing better or worse than before?**

### Reading a results table
Every listed company files its results within 45 days of the end of a quarter. SEBI, the market
regulator, fixes the form of the table. A filing for July to September has six columns: this
quarter, the quarter before, the same quarter last year, the half year, last year's half year,
and the last full year.

`results.py` uses this fixed form in two ways:

1. **Finding the periods.** Column headings are hard to read, above all on scans. So
   `assign_columns()` tries the usual orders of the columns, and keeps the one in which the
   numbers add up: the first quarter plus the second quarter must equal the half year.
2. **Finding mistakes.** `_check_rows()` compares each figure with its neighbours. Revenue plus
   other income must equal total income. Profit divided by earnings per share is the number of
   shares, so it must be about the same in every column. The full-year column must be close to
   the annual report. A figure that fails is kept in the database, but not shown.

About half of these filings are scans. Two problems appeared there:

- **A page that leans.** If a scan is turned by one degree, a figure at the right edge sits beside
  the label of the next row. `tilt_of()` in `ocr.py` tries small angles, and keeps the one that
  puts the words in the fewest lines.
- **Lost points and digits.** OCR reads 9.87 as 987. `_odd_one_out()` notices it, because the number
  of shares would be a hundred times smaller. When a sum does not fit, `_one_slip()` looks for the
  one number that a single slip explains, so that only that number is held back.

**Which profit?** A group prints several: before and after associates, before and after the part of
the minority shareholders. `_fit_to_annual()` takes the line that the annual report also calls
profit. Without this, a bank's four quarters would not add up to its year.

### Up, down or little changed
`changes.py` has one function for this, `change()`, and every page uses it. A change of 2% or
less counts as little changed. The limit is `NEUTRAL`, so you can change it in one place.

Three rules keep the comparison honest:

- **Losses are described in words.** From a loss of 20 to a loss of 10 is "smaller loss".
- **Ratios change in points.** From 4.2% to 3.9% is "-0.3 points", not "-7%".
- **Like for like.** After a merger, a company prints last year's figures again on the new basis.
  `like_for_like()` takes both figures from the same filing when it has both.

Colour is never used alone. About one man in twelve cannot tell red from green, so each colour
always comes with its sign: ▲ ▼ ●.

### Quarters that nobody prints
A filing for September prints the half year. If the April to June quarter is missing, it is the
half year less July to September. `quarters()` in `changes.py` does this, and the page marks such
a figure with a star.

### Fetching without uploading
- **Starter.** `data/starter/` holds the figures that were read from official filings, each with
  its link and page. That is why a new copy of the app is full at the first start. The PDFs are
  not in the project. When you ask for a page, the app downloads that filing, and compares its
  checksum with the one that was read.
- **Feed.** `feeds.py` reads the list of today's announcements that BSE publishes for automatic
  use, and picks the results and annual reports of the 91 companies. Each company words its
  announcements freely, so the words only decide what is worth opening. The document itself decides
  the rest. An annual report is taken only if it has at least 100 pages, names the company, holds
  financial statements, and is for a later year than the stored one.
- **A second look at a new annual report.** Nobody checks it before it is shown. But it prints the
  year before as well, and the results for the new year were filed weeks earlier.
  `doubt_changed_rows()` in `plausible.py` compares both with the stored figures. A row that is
  more than three times too large or too small waits for a review. If nothing fits, it is the
  report of another company, and it is refused.
- **Background work.** `updates.py` runs two threads, one for prices and results and one for
  headlines. A thread lets the page open at once while the work goes on.

NSE's website forbids automatic collection in its terms, so the app does not use it.

### What was removed, and why
| Removed page or part | Why |
|---|---|
| Report library, uploading, administrator | The app fetches everything by itself |
| Review figures | Doubtful figures are left out, so nobody has to check them |
| Compare, Export | The list of companies shows all 91 side by side |
| Formulas, volatility, volume, deepest fall | They took space and did not answer the question |

### Checking one period against the others
**Read:** `plausible.py` and `tests/test_plausible.py`

The sums inside one filing cannot find every mistake. If OCR loses the decimal point in depreciation,
nothing in that column has to add up to it. But the company's other quarters show that it is a
hundred times too large. `find()` compares each cost with the **median** of the other periods, not the
average, because one wrong value moves an average and hardly moves a median. It holds a cost back
only if it is far off both as an amount and as a share of income. A company that doubles its
sales also doubles its costs, and that is not a mistake.

This check was added after every company page was compared with every period it can show: 1,768
comparisons. It found about 40 wrong costs, taxes and provisions that the older checks had missed.

### The dark theme
The colours are in `ui/shared.py` and `.streamlit/config.toml`. The background is a very dark
blue-grey, not black, and the text is soft white, because the strongest contrast tires the eyes. The
text still has more than six times the brightness of the background, above the 4.5 that the web
accessibility rules ask for. Green, red and grey have two versions: one for large bars and a
lighter one for text. Buttons are blue, so that green only ever means "went up".

### Online, for free
Streamlit Community Cloud runs the app from the GitHub repository. Some things had to change:

- **The host forgets files** when the app sleeps. So `missing_days()` in `market.py` first asks for
  the last two weeks, then for one day of every week, and then for the rest. A year can be compared
  after about a minute instead of five.
- **Nobody may have the app open** on the day results come out. So GitHub Actions runs
  `python -m arthanetra collect` every half hour and saves new figures in `data/starter`.
  `update()` in `starter.py` fetches that folder from GitHub, so every running app gets them. Each
  figure carries the first twelve characters of its filing's checksum, not a row number. If the app
  reads the two files a moment apart, a figure can then never land on the wrong company.
- **The app runs for weeks, and many people open it.** Streamlit keeps the result of a slow function
  with `@st.cache_data` and compares the arguments to know when to work it out again. It leaves out
  arguments that begin with an underscore. Version 2 had `_version` there, so an app that was already
  running never showed new figures. On your own computer you restart the app often, so nobody
  noticed. `test_new_results_appear_without_a_restart` now watches over this.
- **New code arrives while the app runs.** Streamlit reads `app.py` again for every visit, but Python
  keeps modules that it has imported. When the page "Coming events" was added, the online app mixed
  the new `app.py` with the old `pages.py` and showed an error. Now `_forget_old_code()` in `app.py`
  notices changed files and imports them again.
- **The computer stands in another country.** So `india_now()` in `db.py` gives the date in India.

### Coming events
Companies must tell the exchange in advance when their board meets about results, and which day counts
for a dividend. `events.py` collects both.

- **Where the dates are.** BSE's web pages about results are drawn by a script that programs may not
  use. But every trading evening BSE prints the same facts in a PDF, the Daily Bulletin: one line for
  each company that announced something that day. So the sum of all bulletins holds every date.
- **Finding a bulletin of an earlier day.** Its address holds a random code, so it cannot be guessed.
  A numbered notice links to it, and the numbers start at 1 every day. `find_bulletin()` looks for the
  last number by halving: 1, 2, 4, 8 and so on until a number is missing, then the middle, then the
  middle again. That needs about ten looks instead of sixty. It is the binary search of your algorithms course.
- **Dates change.** A company can move or cancel a meeting. `store()` finds the stored event that an
  announcement is about, and the latest announcement wins, in whatever order they are read. For results
  the rule is one set for each quarter. An interim and a special dividend can share one record date, so
  dividends are compared by name as well.
- **Record date and ex-date.** Whoever owns the share on the record date gets the dividend. A share that
  you buy arrives one trading day later. So a buyer on the record date is too late, and that day is
  the ex-date. If the record date is on a weekend, the ex-date is the Friday before.

**Try it:** open `tests/test_events.py` and add a line to `BULLETIN` for another company of `CODES`.
The first test fails and shows what was read.

**Try it:** set `NEUTRAL` to 5 in `changes.py`, restart, and see how many companies turn grey on
the first page. Then run the tests, and see which one notices.

---

## Common changes

| I want to | Change |
|---|---|
| Add an older filing | A row in `data/source_manifest.csv`, then `python -m arthanetra batch SYMBOL` |
| Change what counts as "little changed" | `NEUTRAL` in `changes.py` |
| Change a colour | `ui/shared.py`, and the same colour in `.streamlit/config.toml` |
| Show another row on the company page | `ROWS` in `picture.py`, for a metric that is in `metrics.py` |
| Fix a results table that is not read | A test in `tests/test_quarters.py` first, then the rule in `extraction/results.py` |
| Fix a line of the Daily Bulletin that is not read | A line in `BULLETIN` in `tests/test_events.py` first, then the pattern in `events.py` |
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
