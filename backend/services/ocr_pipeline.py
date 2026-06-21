"""
OCR + chunking pipeline.

Flow: scanned file -> raw text (OCR) -> list of individual questions.

OCR engine note: this uses pytesseract (free, runs locally, decent on
clean scans). Telegram forwards are often low-quality photos of paper,
so if accuracy is poor in practice, swap `run_ocr()` to call Google
Cloud Vision or AWS Textract instead — the rest of the pipeline
(chunking) doesn't care where the text came from.
"""

import re
from typing import List, Dict, Optional
from PIL import Image
import pytesseract


def run_ocr(image_path: str) -> str:
    """Run OCR on a single image file and return raw extracted text."""
    img = Image.open(image_path)
    text = pytesseract.image_to_string(img)
    return text


def run_ocr_on_pdf(pdf_path: str) -> str:
    """
    Run OCR on every page of a PDF (scanned papers are usually PDFs of
    photographed pages). Requires pdf2image + poppler-utils installed.
    """
    from pdf2image import convert_from_path
    pages = convert_from_path(pdf_path, dpi=300)
    full_text = []
    for page_img in pages:
        full_text.append(pytesseract.image_to_string(page_img))
    return "\n".join(full_text)


# Common question-paper numbering patterns. Add to this list as you see
# more real paper formats — every professor formats slightly differently.
QUESTION_SPLIT_PATTERNS = [
    r"\n\s*Q\.?\s?\d{1,2}[\.\)]",       # "Q1.", "Q.1)", "Q 12."
    r"\n\s*\d{1,2}\.\s",                 # "1. ", "12. "
    r"\n\s*\(\d{1,2}\)",                 # "(1)"
]

MARKS_PATTERN = re.compile(r"\[?\(?(\d{1,2})\s?[Mm]arks?\)?\]?")
MODULE_PATTERN = re.compile(r"[Mm]odule\s?[-:]?\s?(\d{1,2})")


def chunk_into_questions(raw_text: str) -> List[Dict]:
    """
    Split raw OCR text into individual questions.

    Returns a list of dicts: {"text": str, "marks": int|None, "module_guess": int|None}

    This is a first-pass heuristic splitter using regex. It will not be
    perfect — OCR noise and inconsistent paper formatting guarantee some
    misses. Treat its output as a draft that a human skims before it's
    trusted, especially while you're still tuning the patterns against
    real papers from your channels.
    """
    # Module headers ("Module 4") are split points too, in addition to
    # question markers. Without this, a module header sitting between
    # two questions gets swallowed onto the tail of the PRECEDING
    # question's chunk, and that question ends up tagged with the
    # NEXT module instead of its own — a real bug caught in testing.
    split_patterns = QUESTION_SPLIT_PATTERNS + [r"\n\s*[Mm]odule\s?[-:]?\s?\d{1,2}\b"]
    combined_pattern = "|".join(split_patterns)
    # Insert a marker before every detected split point, then split on it.
    marked = re.sub(combined_pattern, lambda m: "\n<<<QSPLIT>>>" + m.group(0), raw_text)
    raw_chunks = [c.strip() for c in marked.split("<<<QSPLIT>>>") if c.strip()]

    questions = []
    current_module = None

    for chunk in raw_chunks:
        # A chunk that itself STARTS with "Module N" is a header. Record
        # the module, then strip off just the header line — OCR noise
        # sometimes prevents the question right after it from getting
        # its own split point, so the rest of this chunk can still be
        # a real question and shouldn't be thrown away with the header.
        header_match = MODULE_PATTERN.match(chunk)
        if header_match:
            current_module = int(header_match.group(1))
            chunk = chunk[header_match.end():].strip()
            if not chunk:
                continue

        marks_match = MARKS_PATTERN.search(chunk)
        marks = int(marks_match.group(1)) if marks_match else None

        # Strip the leading numbering itself from the stored text
        clean_text = re.sub(r"^\s*(Q\.?\s?\d{1,2}[\.\)]|\d{1,2}\.\s|\(\d{1,2}\))", "", chunk).strip()

        # Skip fragments that are clearly not real questions: too short,
        # or look like a paper header (title/subject line) rather than
        # an actual question. This heuristic checks for common
        # question-style openings — extend the list as you see more
        # real papers come through.
        QUESTION_INDICATORS = (
            "explain", "what", "write", "differentiate", "discuss", "define",
            "list", "describe", "compare", "how", "why", "state", "derive",
            "illustrate", "solve", "calculate", "design", "draw", "?"
        )
        if len(clean_text) < 8:
            continue
        if not any(ind in clean_text.lower() for ind in QUESTION_INDICATORS):
            continue

        questions.append({
            "text": clean_text,
            "marks": marks,
            "module_guess": current_module,
        })

    return questions


def process_paper(file_path: str) -> Dict:
    """End-to-end: OCR a file, chunk it, return raw text + structured questions."""
    if file_path.lower().endswith(".pdf"):
        raw_text = run_ocr_on_pdf(file_path)
    else:
        raw_text = run_ocr(file_path)

    questions = chunk_into_questions(raw_text)
    return {"raw_text": raw_text, "questions": questions}
