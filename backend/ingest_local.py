"""
Local batch ingestion.

This replaces "a bot that auto-pulls from Telegram" with a workflow you
fully control: you manually save papers (from wherever you already
have access to them) into the `incoming/` folder, list them in
`manifest.csv`, and this script OCRs + chunks + stores all of them in
one run, talking to your own locally running backend.

Why a manifest instead of guessing subject/exam/year from filenames:
filenames from Telegram forwards are inconsistent ("IMG_2034.jpg",
"Untitled (1).pdf"), so guessing would silently mistag papers. A
manifest takes 30 seconds per paper to fill in and guarantees correct
tagging -- much cheaper than fixing bad data later in the importance
ranking.

Usage:
    1. Make sure the backend is running:  uvicorn main:app --reload --port 8000
    2. Drop paper files (images or PDFs) into backend/incoming/
    3. Fill in incoming/manifest.csv (a template is auto-created on first run)
    4. Run:  python ingest_local.py
"""

import csv
import os
import sys
import requests

API_BASE = "http://localhost:8000"
INCOMING_DIR = os.path.join(os.path.dirname(__file__), "incoming")
MANIFEST_PATH = os.path.join(INCOMING_DIR, "manifest.csv")

MANIFEST_HEADER = ["filename", "subject_name", "subject_code", "exam_type", "year", "source"]


def ensure_manifest_template():
    """Create an empty manifest with the right columns if one doesn't exist yet."""
    if os.path.exists(MANIFEST_PATH):
        return
    os.makedirs(INCOMING_DIR, exist_ok=True)
    with open(MANIFEST_PATH, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(MANIFEST_HEADER)
        writer.writerow(["dbms_cat2_2023.jpg", "Database Management Systems", "CSE2005", "CAT2", "2023", "manual"])
    print(f"Created template manifest at {MANIFEST_PATH}")
    print("Fill it in (one row per file in incoming/), then re-run this script.")


def get_or_create_subject(name: str, code: str) -> int:
    resp = requests.get(f"{API_BASE}/subjects", params={"q": name})
    resp.raise_for_status()
    matches = [s for s in resp.json() if s["name"].strip().lower() == name.strip().lower()]
    if matches:
        return matches[0]["id"]

    resp = requests.post(f"{API_BASE}/subjects", data={"name": name, "code": code or None})
    resp.raise_for_status()
    return resp.json()["id"]


def ingest_row(row: dict) -> None:
    filename = row["filename"].strip()
    file_path = os.path.join(INCOMING_DIR, filename)
    if not os.path.exists(file_path):
        print(f"  SKIP — file not found: {file_path}")
        return

    subject_id = get_or_create_subject(row["subject_name"].strip(), row.get("subject_code", "").strip())

    with open(file_path, "rb") as f:
        resp = requests.post(
            f"{API_BASE}/papers/upload",
            data={
                "subject_id": subject_id,
                "exam_type": row["exam_type"].strip().upper(),
                "year": row["year"].strip() or None,
                "source": row.get("source", "").strip() or "manual_local_ingest",
            },
            files={"file": (filename, f)},
        )
    if resp.status_code != 200:
        print(f"  FAILED ({resp.status_code}): {filename} — {resp.text[:200]}")
        return

    result = resp.json()
    print(f"  OK — {filename}: {result['questions_extracted']} questions extracted (paper_id={result['paper_id']})")


def main():
    if not os.path.exists(MANIFEST_PATH):
        ensure_manifest_template()
        return

    try:
        requests.get(f"{API_BASE}/subjects", timeout=3)
    except requests.exceptions.ConnectionError:
        print(f"Can't reach the backend at {API_BASE}.")
        print("Start it first:  uvicorn main:app --reload --port 8000")
        sys.exit(1)

    with open(MANIFEST_PATH, newline="") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        print("Manifest is empty — add rows for the files in incoming/ and re-run.")
        return

    print(f"Processing {len(rows)} paper(s) from manifest...\n")
    for row in rows:
        print(f"-> {row['filename']}")
        ingest_row(row)

    print("\nDone. Run /subjects/{id}/match-syllabus after this if you've uploaded a syllabus,")
    print("so the new questions get mapped to modules too.")


if __name__ == "__main__":
    main()
