# ARTHANETRA

**[Open the app](https://arthanetra.streamlit.app/)** (free hosting: if it is asleep, click the button to wake it)

ARTHANETRA shows how 91 Indian companies are doing, quarter by quarter and year by year.
It fetches the companies' official results by itself, reads the figures from the PDFs,
and compares each period with an earlier one.

- **Green ▲** went up, **red ▼** went down, **grey ●** changed by 2% or less.
- Every figure has a link to the page of the filing that it came from.
- Below the figures are a stock analysis (past BSE prices) and a sentiment analysis
  (recent headlines and the annual report).
- A page of coming events gives the dates of the next results and dividends.

It describes the past only. It gives no investment advice and no predictions.

The dark theme is easy on the eyes. Buttons are blue, so that green always means "went up".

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
python -m arthanetra start
```

The app opens at <http://127.0.0.1:8501>. Press **Ctrl+C** in the terminal to stop it.
Next time you need only the second and the last line.

On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`.

## You never upload a report

| What | Where it comes from | When |
|---|---|---|
| Quarterly and yearly figures | Official filings on BSE. The figures come with the app in `data/starter`, each with its link and page | At the first start |
| New quarterly results and annual reports | BSE's announcements feed and the filing it points to | Every 30 minutes, on GitHub and in every open app |
| Dates of coming results and dividends | BSE's Daily Bulletin, and the companies' announcements | Every 30 minutes, on GitHub and in every open app. The bulletin itself comes out on the evening of every trading day |
| Share prices | BSE's daily price files | While the app is open. The first time, one year can be compared after about a minute, and every day is there after about five |
| Headlines | [GDELT](https://www.gdeltproject.org/), a free public news index | When you open a company |
| The text of the latest annual report | The official filing | The first time you ask a question about that company |

**BSE's feed holds only today's filings.** So GitHub looks at it every half hour from 09:37 to 23:53
India time, every day ([new-results.yml](.github/workflows/new-results.yml)). It reads each new
filing, checks it and saves the figures in `data/starter`. The online app and every copy on a
computer fetch them from there while they are open, and show them without a restart.
The results for January to March also hold the full year, so the yearly pages grow by themselves too.
Annual reports follow, mostly from May to September. A new one renews the yearly figures, the
sentiment of the report and the answers on the Ask page.
Results are filed mostly from the middle of January, April, July and October, for about a month.

## The four pages

1. **All companies.** The latest quarter or year of every company: sales, profit and share
   price, with the change of each. Click a heading to sort. Click a company to open it.
2. **Company.** Choose a quarter or a financial year, and the period to compare it with.
3. **Coming events.** The days on which companies publish results, and the record dates of dividends,
   with the amount when it is known. Each date links to its source. Companies without a date are listed too.
4. **Ask.** Questions about one company, answered from its annual report with page numbers.

## How it is online for free

[Streamlit Community Cloud](https://streamlit.io/cloud) runs <https://arthanetra.streamlit.app/>
from this repository at no cost. To put up a copy of your own:

1. Sign in at <https://share.streamlit.io> with GitHub.
2. Click **Create app**, then **Yup, I have an app**.
3. Click **Paste GitHub URL** and paste
   `https://github.com/Samapth-003/Arthanetra/blob/main/arthanetra/ui/app.py`.
4. In **App URL**, type the name you want. The Python version is 3.12, and no secrets are needed.
5. Click **Deploy**. The first start takes a few minutes.

Every change on the `main` branch reaches the online app by itself. A free app goes to sleep after
12 hours without visitors, and any visitor can wake it with one click. It then fetches the share
prices again, because the free host does not keep files.

## Commands

| Command | What it does |
|---|---|
| `python -m arthanetra start` | Starts the app |
| `python -m arthanetra update` | Fetches new results and prices without opening the app |
| `python -m arthanetra coverage` | Lists the filings you have |
| `python -m arthanetra ask INFY "What was consolidated revenue in FY2025-26?"` | Answers in the terminal |
| `python -m arthanetra start --with-api` | Also starts the web API, for programmers |
| `python -m arthanetra batch INFY` | Fetches filings of Infosys that you added to `data/source_manifest.csv` |
| `python -m arthanetra save-starter` | Writes your stored figures to `data/starter` |

`python -m arthanetra --help` shows the rest.

## Optional: semantic search and a local language model

The app works without these.

```powershell
python -m pip install -r requirements-ml.txt
python -m arthanetra index
```

The first use downloads the search model from Hugging Face. To turn on the language
model as well, add this line to a file named `.env` in the project folder, and restart:

```
ARTHANETRA_LLM_BACKEND=transformers
```

Everything runs on your computer. The app contacts other sites only to download filings,
prices, headlines and models.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
python -m ruff check .
```

The tests draw their own small PDFs, so they need no internet. GitHub Actions runs them on
Windows and Linux after every push. A second workflow, **Windows app**, follows this README
on a clean Windows computer, opens every page and keeps the pictures.

## Troubleshooting

| Problem | What to do |
|---|---|
| "running scripts is disabled on this system" | Run `Set-ExecutionPolicy -Scope Process Bypass`, then activate again. It affects only this window |
| `py` is not recognised | Reinstall Python and tick **Add python.exe to PATH** |
| "No module named streamlit" | The environment is not active. Run `.\.venv\Scripts\Activate.ps1` |
| Port 8501 is in use | Add `ARTHANETRA_UI_PORT=8601` to `.env` |
| No share prices | They are still being fetched. The bottom of the page says how far it is |
| No headlines | GDELT is often busy. The app tries again after five minutes |
| A quarter is missing | Its filing is not in the app yet, or its figures failed a check. See below |
| "ConnectionResetError: [WinError 10054]" in the terminal | Nothing is wrong. Windows prints it when a browser tab closes or reloads |

## Known limits

- **Not every company is up to date.** 76 of the 91 companies are up to September 2026 and 12 are
  at June 2026. GMR Airports is at December 2025, City Union Bank at June 2025, and BSE has only
  its annual report, because it files its own results on NSE's website. NSE's terms do not allow
  programs to collect its pages.
- **Not every company has a long history.** 31 companies have only three or four quarters. The
  others have six or more.
- **New results are found only on the day they are filed**, because BSE's feed holds one day. If
  GitHub cannot read a filing on that day, it is missed. GitHub also stops scheduled work
  when nothing changes in the repository for 60 days. You can turn it on again under **Actions**.
- **An annual report is found by the words of its announcement.** From May to September the app also
  looks at announcements that say nothing, such as "General update". If a report is still missed, the
  yearly figures come from the results for March, and Ask and the report sentiment keep using the
  report before. You can add it with `python -m arthanetra import INFY report.pdf`.
- **Most coming dates appear only one to three weeks ahead,** because companies announce them late.
  Until then the company is listed as having no date. BSE Limited has no dates here, because it
  announces them on NSE's website. If the app and GitHub do not run for more than a week, the
  bulletins of the days before that are not read any more.
- **The ex-date of a dividend is worked out,** not read. The app knows weekends, but not market
  holidays. Look at the source before you act on it.
- **A figure that fails a check is left out.** A dash means that the app could not read or could not
  confirm it. About 2% of the main figures of the latest quarter are missing for this reason.
- **Checked does not mean certain.** Compare a figure with its source page before you rely on it.
- The app describes the past. It gives no advice and makes no predictions.

[The evaluation](docs/evaluation.md) says how these numbers were measured.

## Project layout

```
arthanetra/            application code
  extraction/          PDF reading, OCR, results tables, statements, checks
  retrieval/           passages, vectors, search
  ui/                  the four pages
data/                  companies, their types, links to official filings
  starter/             the figures that come with the app, each with its link and page
docs/                  guide, architecture, data dictionary, evaluation
eval/                  questions and expected answers
scripts/               evaluation, sentiment training, screen check
tests/                 automated tests
var/                   your database, PDFs and models (never in Git)
```

## Data and names

Company names and symbols belong to their owners. The 91 companies are a chosen
list, not a statement about current index or exchange membership. Filings are
published by the companies. This project holds figures and links, not the filings.
The sentiment model was trained on [SEntFiN](https://huggingface.co/datasets/tasksource/sentfin)
(MIT licence, copyright 2021 Ankur Sinha, Satishwar Kedas, Rishu Kumar and Pekka Malo).

No licence has been chosen for this code yet. People can read it, but they need the owner's
permission to reuse it.
