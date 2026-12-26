# ARTHANETRA

ARTHANETRA reads published reports of 91 Indian companies and shows where every
number came from. It extracts financial statements from PDFs, charts them, answers
questions with page citations, and says so when it cannot verify an answer.

It covers historical reporting only. It gives no investment advice, share prices or
predictions.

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

On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

## Add reports

The app starts empty. Choose one way to add a report:

**Download official filings.** This reads `data/source_manifest.csv`, which lists
filings on the BSE website. You can stop it at any time and run it again to continue.

```powershell
python -m arthanetra batch INFY
```

**Import a PDF you already have.** This also works for sites that refuse automatic
downloads, such as infosys.com: open the link in your browser and save the file.

```powershell
python -m arthanetra import INFY "C:\Users\you\Downloads\consolidated.pdf" --fiscal-year 2025
```

**Use the app.** Sign in under **Administrator**, then open **Report library**.

**Try it with no internet.** This makes a small invented report. It is labelled as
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
| `python -m arthanetra batch --retry` | Tries finished rows again |
| `python -m arthanetra index` | Adds semantic search to reports you already have |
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

**OCR for scanned pages**

```powershell
python -m pip install -r requirements-ocr.txt
```

Everything runs on your computer. Your documents are never uploaded.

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
| 15 reports | 154 MB of PDFs and 83 MB of database |

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python -m ruff check .
```

The tests draw their own small PDFs, so they need no internet and no models. GitHub
Actions runs the same tests on Windows and Linux once you push the project.

To repeat the evaluation on real reports:

```powershell
python -m arthanetra batch INFY TCS HDFCBANK SBIN WIPRO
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
| "Reading this PDF took too long" | Set `ARTHANETRA_PARSER_TIMEOUT_SECONDS=600` in `.env` |
| ₹ looks wrong in Excel | Use **Data > From Text/CSV** and choose UTF-8 |

## Known limitations

- **New layouts can be missed.** The code was right on every report used to build it, then
  missed all 12 figures on the first unseen company, Wipro. After those fixes, it found
  21 of 24 on two more. See [the evaluation](docs/evaluation.md).
- **Coverage is small.** The manifest has official links for 7 of the 91 companies. The
  others are in the catalogue but have no reports yet.
- **Scanned pages need a person.** Many figures read by OCR wait for review.
- **Insurers and non-bank lenders** have their own metric definitions, but have not been
  tested on real reports.
- **Company types** in `data/company_profiles.csv` were assigned while building this
  project. Check a company's type before relying on a comparison.
- **Narrative answers are quotations.** They can include a sentence that is only loosely
  related. Read the source page.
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
scripts/               sample report and evaluation
tests/                 automated tests
var/                   your database, PDFs and models (never in Git)
```

## Data and names

Company names and symbols belong to their owners. The 91 companies are a chosen
list, not a statement about current index or exchange membership. Reports are
published by the companies. This project does not include them.
