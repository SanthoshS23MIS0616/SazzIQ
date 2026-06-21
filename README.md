# PYQ Register — Previous Year Question Intelligence System

A complete, locally-run system: search a subject, then either (1) upload
a syllabus and get PYQs mapped module-by-module, (2) filter straight to
CAT-1 / CAT-2 / FAT papers, or (3) search by topic and see which past
questions match, ranked by how often that question (or a reworded
version of it) has actually come up.

This runs entirely on your own laptop — SQLite database, local file
storage, nothing deployed anywhere. Everything below has been run and
tested end-to-end (OCR on real synthetic scans, syllabus PDF parsing,
syllabus matching, topic search, duplicate-question clustering) before
being handed to you.

## Project structure

```
pyq-system/
  backend/
    main.py                    FastAPI app — all the API endpoints
    models.py                  Database schema (SQLAlchemy)
    database.py                DB connection (SQLite by default)
    requirements.txt
    ingest_local.py            Batch-process papers you've saved locally
    incoming/                  Drop paper files here for batch ingestion
    uploads/                   Where uploaded paper files get stored
    services/
      ocr_pipeline.py          Scan -> text -> individual questions
      topic_matcher.py         Topic matching + importance scoring
      syllabus_parser.py       Syllabus PDF -> per-module text
  frontend/
    index.html                 Single-page search UI (no build step needed)
```

## Setup (one-time)

```bash
cd backend
pip install -r requirements.txt
sudo apt-get install tesseract-ocr poppler-utils   # OCR engine + PDF support
```

## Running it

```bash
cd backend
uvicorn main:app --reload --port 8000
```

Then open `frontend/index.html` directly in a browser (it talks to
`http://localhost:8000` — the `API_BASE` constant at the top of the
`<script>` tag is where you'd point it if you ever deploy the backend
elsewhere). Or visit `http://localhost:8000/docs` for an interactive
API tester.

## Getting papers in: the local-first workflow

There's deliberately no auto-scraper bundled here. Instead:

1. Save papers (from wherever you already have access — your own
   notes, papers shared in your batch, whatever you're allowed to use)
   into `backend/incoming/`.
2. Run `python ingest_local.py` once. On first run it creates a
   `manifest.csv` template in that folder.
3. Fill in one row per file — subject name, exam type, year, source —
   and re-run `python ingest_local.py`. It OCRs, chunks, and stores
   every file in the manifest in one pass, against your locally running
   backend.
4. If you've uploaded a syllabus for that subject, hit
   `POST /subjects/{id}/match-syllabus` afterward (via `/docs`) to map
   the new questions into modules.

This keeps you in control of exactly what goes in and where it came
from — the `source` column in the manifest is there specifically so you
have a record per paper if you ever need to trace or remove something.

## How the three modes map to endpoints

| Plan feature | Endpoint |
|---|---|
| Search subject | `GET /subjects?q=` |
| Upload syllabus (pre-typed module text) | `POST /subjects/{id}/syllabus` |
| Upload syllabus (actual PDF) | `POST /subjects/{id}/syllabus/upload-pdf` |
| Mode 1: full module-wise mapping | `POST /subjects/{id}/match-syllabus` then `GET /subjects/{id}/modules/{module_id}/questions` |
| Mode 2: just CAT-2 (or CAT-1/FAT) papers | `GET /papers?subject_id=&exam_type=` |
| Mode 3: "important topic" search | `GET /subjects/{id}/topic-search?query=` |
| Important questions (recurrence ranking) | `GET /subjects/{id}/important-questions?exam_type=&module_number=` |
| Ingest one scanned paper via API directly | `POST /papers/upload` (multipart: file + subject_id + exam_type + year + source) |
| Batch ingest from `incoming/` | `python ingest_local.py` |

## What's been tested, end to end, before this was handed to you

- Full database schema and all relationships
- OCR → chunking → storage pipeline, run against real (synthetically
  generated, OCR'd for real) scanned papers
- Module-tracking through a multi-module paper, including the
  module-header-swallowing bug fix
- Syllabus PDF upload → automatic per-module splitting, run against a
  real multi-module syllabus PDF
- TF-IDF + stemming topic matcher correctly grouping reworded
  questions ("normalization" / "discuss normal forms") as the same topic
- Near-duplicate clustering correctly identifying a question asked in
  both 2022 and 2023 (reworded) as one "asked 2×" entry, the actual
  headline feature
- The batch ingestion script (`ingest_local.py`), run against a live
  local server, correctly tagging and storing two papers from a manifest
- The frontend's module dropdown, exam filters, and topic search,
  manually verified against live endpoints

## What's still a deliberate placeholder

- **Embeddings instead of TF-IDF** — the current topic matcher uses
  stemmed TF-IDF, which works well for shared-vocabulary rewordings but
  won't catch a question and topic that are worded completely
  differently but mean the same thing. Swap `TopicMatcher` for one
  built on `sentence-transformers` (`all-MiniLM-L6-v2`) when you want
  better recall — the function signatures are written so that swap
  doesn't touch any calling code.
- **Cloud OCR** — `pytesseract` is solid on clean scans but will
  degrade on noisy real-world photos. If accuracy is a problem in
  practice, swap `run_ocr()` in `ocr_pipeline.py` for Google Cloud
  Vision or AWS Textract — same code structure either way.
- **A review/correction UI** — there's no admin screen yet to skim and
  fix bad OCR output before it's trusted. Worth adding before you lean
  on the importance ranking heavily, since one badly-chunked paper can
  skew a recurrence count.

## Moving past SQLite

`database.py` has one line — `DATABASE_URL` — that needs to change to
a Postgres connection string when you're past single-laptop scale.
Nothing else in the codebase needs to change for that swap.

## Why there's no Telegram/site scraper bundled

This deliberately doesn't include an automated downloader for Telegram
channels or third-party sites — that crosses from "your private study
tool" into "a tool that systematically harvests and redistributes
content you don't have rights to," and given this is tied to your name
and college, that's not a risk worth building in. The manifest-based
local ingestion above gets you the same end state (papers in the
system, searchable, ranked) for anything you save yourself, without
that exposure.
