# Architecture

```mermaid
flowchart TB
    subgraph Entry["Ways in"]
        UI["Streamlit app, four pages<br/>arthanetra/ui"]
        CLI["Command line<br/>cli.py"]
        API["Web API, optional<br/>api.py"]
    end
    SVC["Service layer<br/>service.py"]
    UI --> SVC
    API --> SVC
    CLI --> SVC

    subgraph Import["Importing a report"]
        FETCH["Approved HTTPS sites only<br/>fetch.py"]
        READ["PDF reader in a separate process<br/>extraction/reader.py, worker.py"]
        OCR["OCR for scanned pages<br/>extraction/ocr.py"]
        RESULTS["Quarterly results table<br/>extraction/results.py"]
        STAT["Statement finder<br/>extraction/statements.py, metrics.py"]
        VERIFY["Issuer and accounting checks<br/>extraction/verify.py"]
        CHUNK["Passages and vectors<br/>retrieval/chunk.py, embed.py"]
    end
    SVC --> FETCH --> READ
    SVC --> READ
    READ -- "pages with no usable text" --> OCR --> STAT
    OCR --> RESULTS
    READ -- "quarterly filing" --> RESULTS --> VERIFY
    READ --> STAT --> VERIFY
    READ --> CHUNK

    DB[("SQLite<br/>db.py")]
    PDF[("PDF files<br/>var/pdfs")]
    VERIFY --> DB
    CHUNK --> DB
    READ --> PDF

    subgraph Answer["Answering a question"]
        ROUTE["Question router<br/>qa.py"]
        NUM["Validated figures and Decimal arithmetic<br/>records.py, calculations.py"]
        FIND["Keyword search, plus FAISS if installed<br/>retrieval/search.py"]
        LLM["Local model, optional<br/>llm.py"]
        CHECK["Citation check<br/>qa.check_draft"]
    end
    SVC --> ROUTE
    ROUTE -- "a number" --> NUM
    ROUTE -- "an explanation" --> FIND
    FIND --> LLM --> CHECK
    FIND -- "quoted excerpts" --> OUT["Answer with page citations"]
    CHECK -- "passed" --> OUT
    CHECK -- "failed: use the excerpts" --> OUT
    NUM --> OUT
    DB --> NUM
    STARTER["Figures that come with the app<br/>data/starter, starter.py"] --> DB
    FEED["BSE announcements feed<br/>feeds.py, updates.py"] -- "new results" --> FETCH
    BULLETIN["BSE Daily Bulletin<br/>events.py"] -- "result and dividend dates" --> DB
    DB --> CHANGE["Quarter against quarter, year against year<br/>changes.py, picture.py"]
    CHANGE -- "company page and list" --> UI
    PRICE["BSE daily price files<br/>market.py"] --> DB
    NEWS["GDELT headlines<br/>sentiment.py"] --> DB
    SVC -- "company page" --> TONE["Price analysis and tone<br/>market.py, sentiment.py"]
    DB --> TONE
    DB --> FIND
```

## Why it is built this way

- **One service layer.** The app, the API and the command line call the same
  functions, so a rule such as the 91-company list is enforced once.
- **Numbers never come from a language model.** Numeric questions read validated
  rows from the database, and Python does the arithmetic with `Decimal`.
- **The PDF reader is a separate process.** A damaged file can hang or crash a
  reader. A separate process can be stopped after a time limit.
- **Company first, search second.** Every search is limited to the reports of one
  company before anything is ranked. The FAISS index is built in memory from only
  those passages, so another company's text cannot appear.
- **Everything hangs off the report.** Figures, passages and vectors are deleted by
  the database when their report is deleted. Saved model answers for that company
  are cleared at the same time.
- **Uncertain means not used.** A figure that fails a check is stored with the reason,
  but charts, tables and answers use only figures that passed.
- **Figures travel, PDFs do not.** The project holds the figures and the links in
  `data/starter`. A PDF is downloaded only when its page or its text is needed, and its
  checksum must match the file that was read.
- **One rule for every change.** `change()` in `changes.py` decides between up, down and
  little changed. No page has its own version.
- **Fetching runs beside the page.** `updates.py` uses background threads, so the app opens
  at once and a site that does not answer cannot block it.

## Security limits

The app listens only on `127.0.0.1`. It needs no sign-in, because only someone using
this computer can reach it. In the optional web API, adding, reviewing and deleting need
an administrator password. `fetch.py` contacts only the approved HTTPS sites
and checks every redirect. This is not enough protection for a public server: that
would also need HTTPS, user accounts and rate limits.
