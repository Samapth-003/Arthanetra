# ARTHANETRA

ARTHANETRA reads published reports of 91 Indian companies and shows where every
number came from. It extracts financial statements from PDFs, charts them, answers
questions with page citations, and says so when it cannot verify an answer.

Each company page also has a stock analysis, based on past BSE prices, and a sentiment
analysis of recent headlines and the annual report.

It describes the past only. It gives no investment advice and no predictions.

- [How it was built, phase by phase](docs/guide.md) (start here to learn the code)
- [Architecture](docs/architecture.md) and [data dictionary](docs/data-dictionary.md)
- [Evaluation: what it gets right and wrong](docs/evaluation.md)
- [Demo script](docs/demo-script.md)

## Set up on Windows

You need Windows 10 or 11, 64-bit [Python 3.12](https://www.python.org/downloads/)
and VS Code. During the Python installation, tick **Add python.exe to PATH**.

Open the project folder in VS Code, choose **Terminal > New Terminal**, and run
these lines one at a time:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m arthanetra init
python -m arthanetra start
```

`init` prints an administrator password and saves it in the file `.env`. The app
opens at <http://127.0.0.1:8501>. The API documentation is at
<http://127.0.0.1:8000/docs>. Press **Ctrl+C** to stop both.

Next time you need only two lines:

```powershell
.\.venv\Scripts\Activate.ps1
python -m arthanetra start
```

**To update an older copy,** run `git pull`. If you use the ZIP, unzip the new version to a new
folder, copy `.env` and the `var` folder into it, and create the environment as above. Then
read your stored reports again with the new code:

```powershell
python -m pip install -r requirements.txt
python -m arthanetra reread
```

On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

## Add reports

The app starts empty. Choose one way to add a report:

**Download official filings.** `data/source_manifest.csv` lists an official annual report
for every one of the 91 companies. Name the companies you want, or leave the names out to
get all of them.

```powershell
python -m arthanetra batch INFY HDFCBANK ITC
python -m arthanetra batch
```

All companies together need about 2.5 GB of disk space and take one to two hours,
depending on your connection. You can stop at any time and run it again to continue.

**Import a PDF you already have.** This also works for sites that refuse automatic
downloads, such as infosys.com: open the link in your browser and save the file.

```powershell
python -m arthanetra import INFY "C:\Users\you\Downloads\consolidated.pdf" --fiscal-year 2025
```

**Use the app.** Sign in under **Administrator**, then open **Report library**.

## Add share prices and headlines

```powershell
python -m arthanetra prices
python -m arthanetra news INFY TCS
```

`prices` downloads one official BSE file for each trading day of the last year, for all
companies together. The first run takes about 15 to 20 minutes. Later runs fetch only the
missing days. BSE's files have 90 of the 91 companies, because BSE does not list its own shares.

`news` sends the company's name to [GDELT](https://www.gdeltproject.org/), a free public
news index, and keeps headlines that name the company. If it answers "status 429", it is
busy: wait a minute and try again.

## Try it with no internet

**Use the sample report.** This makes a small invented report. It is labelled as
synthetic and never counts as coverage.

```powershell
python -m pip install -r requirements-dev.txt
python scripts/make_sample.py
python -m arthanetra import INFY sample-report.pdf
```

## Commands

| Command | What it does |
|---|---|
| `python -m arthanetra start` | Starts the app and the API |
| `python -m arthanetra coverage` | Lists the reports you have |
| `python -m arthanetra ask INFY "What was consolidated revenue in FY2024-25?"` | Answers in the terminal |
| `python -m arthanetra batch` | Imports every report in the manifest |
| `python -m arthanetra batch --retry` | Also tries reports again that you deleted |
| `python -m arthanetra index` | Adds semantic search to reports you already have |
| `python -m arthanetra prices` | Downloads missing BSE price files |
| `python -m arthanetra news INFY` | Gets recent headlines about Infosys |
| `python -m arthanetra reread` | Reads the stored PDFs again. Run it after you update the code |
| `python -m arthanetra delete 3` | Deletes report 3 and everything taken from it |

## Optional parts

The app works without these. Add them later if you want them.

**Semantic search and a local language model**

```powershell
python -m pip install -r requirements-ml.txt
python -m arthanetra index
```

The first use downloads the search model from Hugging Face. To turn on the language
model as well, add this line to `.env` and restart:

```
ARTHANETRA_LLM_BACKEND=transformers
```

To try FinBERT for sentiment, add `ARTHANETRA_SENTIMENT_BACKEND=finbert`. This downloads
about 440 MB the first time. It is less accurate on Indian headlines than the built-in model.

**OCR for scanned pages**

```powershell
python -m pip install -r requirements-ocr.txt
```

Everything runs on your computer. Your documents are never uploaded. The app contacts
other sites only to download reports, prices, headlines and models when you ask for them.

### Speed and storage

Measured on Linux with 4 processor cores and 16 GB of memory, without a graphics card.

| Item | Measured |
|---|---|
| Core packages | about 580 MB |
| Core, search, language model and OCR packages (Linux GPU build of PyTorch) | 7.6 GB |
| Search model | 88 MB |
| Language model | 2.9 GB, and 4 GB of memory while running |
| Reading a 350 to 520 page report | 14 to 41 seconds |
| The same with semantic search added | about 1 to 2 minutes |
| OCR | about 1 minute a page while other work was running |
| A number question | under 0.1 second |
| A narrative question | under 1 second |
| A language model answer | about 40 seconds |
| 104 reports | 1.7 GB of PDFs and 0.3 GB of database |

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python -m ruff check .
```

The tests draw their own small PDFs, so they need no internet and no models. GitHub
Actions runs the same tests on Windows and Linux after every push. A second workflow,
**Windows app**, follows this README on a clean Windows computer, imports real reports,
opens every screen and keeps the pictures.

To repeat the evaluation on real reports:

```powershell
python -m arthanetra batch INFY TCS HDFCBANK SBIN WIPRO SUNPHARMA TITAN
python scripts/evaluate.py
```

## Troubleshooting

| Problem | What to do |
|---|---|
| "running scripts is disabled on this system" | Run `Set-ExecutionPolicy -Scope Process Bypass`, then activate again. It affects only this window |
| `py` is not recognised | Reinstall Python and tick **Add python.exe to PATH** |
| "No module named streamlit" | The environment is not active. Run `.\.venv\Scripts\Activate.ps1` |
| Port 8501 or 8000 is in use | Set `ARTHANETRA_UI_PORT=8601` and `ARTHANETRA_API_PORT=8100` in `.env` |
| Forgotten administrator password | Open `.env` and read `ARTHANETRA_ADMIN_PASSWORD` |
| A download fails with status 403 | The site refuses automatic downloads. Save the PDF in your browser and import the file |
| A report is quarantined | Read the reason in **Report library**. The usual cause is the wrong company, or a period you already have |
| A figure is missing | Look in **Review figures**. If it is not there, its row label was not recognised |
| "Reading this PDF took too long" | Set `ARTHANETRA_PARSER_TIMEOUT_SECONDS=1800` in `.env` |
| "ConnectionResetError: [WinError 10054]" in the terminal | Nothing is wrong. Windows prints it when a browser tab closes or reloads |
| ₹ looks wrong in Excel | Use **Data > From Text/CSV** and choose UTF-8 |

## Known limitations

- **New layouts can be missed.** On 42 reports it had never seen, the app found 78% of the
  main figures, held 9% for review and missed 13%. Two of the figures it showed were wrong.
  Those causes are fixed, but expect gaps in next year's reports. See
  [the evaluation](docs/evaluation.md).
- **Some totals are not printed.** A few companies print the parts of revenue or equity
  without a total. The app shows a gap, because it never shows a number without a source.
- **Scanned pages need a person.** Many figures read by OCR wait for review.
- **Company types** in `data/company_profiles.csv` were checked against the form of each
  company's own balance sheet. The `industry` column is the listed industry, where known.
- **Narrative answers are quotations.** They can include a sentence that is only loosely
  related. Read the source page.
- **Sentiment is a rough guide.** On text it had never seen, it was right for 80% of Indian
  headlines and 78% of annual report sentences. It misses many of the negative sentences in
  reports, which are rare and politely worded.
- **Prices are from BSE only** and do not include dividends. Bonus issues that
  change the price by less than a third are not detected by themselves. Add them to
  `data/share_changes.csv`, as was done for City Union Bank.
- **For one person on one computer.** It is not built to run as a public website.

## Project layout

```
arthanetra/            application code
  extraction/          PDF reading, OCR, statement tables, checks
  retrieval/           passages, vectors, search
  ui/                  Streamlit pages
data/                  companies, their types, and official report links
docs/                  guide, architecture, data dictionary, evaluation
eval/                  questions and expected answers
scripts/               sample report, evaluation, sentiment training, screen check
tests/                 automated tests
var/                   your database, PDFs and models (never in Git)
```

## Data and names

Company names and symbols belong to their owners. The 91 companies are a chosen
list, not a statement about current index or exchange membership. Reports are
published by the companies. This project does not include them.
