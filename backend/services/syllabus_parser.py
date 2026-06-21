"""
Syllabus PDF parsing.

Splits an uploaded syllabus PDF into per-module text using pdfplumber.
VIT syllabus PDFs are text-based (not scanned), so pdfplumber's text
extraction works directly -- no OCR needed for this one.

This is heuristic, like the question chunker: it looks for "Module N"
headers (the standard VIT syllabus format) and splits on them. If a
syllabus uses an unusual layout, the split may need manual correction
afterward -- that's expected, this gets you 90% of the way there
automatically instead of 0%.
"""

import re
from typing import List, Dict

MODULE_HEADER_PATTERN = re.compile(
    r"\n\s*MODULE[\s\-:]*([0-9]{1,2})\s*[:\-]?\s*([^\n]{0,80})", re.IGNORECASE
)


def extract_text_from_pdf(pdf_path: str) -> str:
    """Pull all text out of a syllabus PDF, page by page."""
    import pdfplumber
    full_text = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            full_text.append(text)
    return "\n".join(full_text)


def split_into_modules(raw_text: str) -> List[Dict]:
    """
    Find every "Module N: <title>" header and split the syllabus text
    between consecutive headers into that module's content.

    Returns: [{"module_number": int, "title": str, "topics_raw": str}, ...]
    """
    matches = list(MODULE_HEADER_PATTERN.finditer(raw_text))
    if not matches:
        # No module headers found at all -- hand back nothing rather than
        # guessing. Caller should fall back to manual module entry.
        return []

    modules = []
    for i, m in enumerate(matches):
        module_number = int(m.group(1))
        title = m.group(2).strip(" :-\t") or f"Module {module_number}"
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_text)
        body = raw_text[start:end].strip()

        # Body sometimes starts with stray punctuation left over from the
        # header line -- trim it so topics_raw is clean for the matcher.
        body = re.sub(r"^[\s:\-]+", "", body)

        modules.append({
            "module_number": module_number,
            "title": title,
            "topics_raw": body[:1500],  # cap length; matcher doesn't need the whole page
        })

    return modules


def parse_syllabus_pdf(pdf_path: str) -> List[Dict]:
    """End-to-end: PDF -> raw text -> per-module dicts ready for the DB."""
    raw_text = extract_text_from_pdf(pdf_path)
    return split_into_modules(raw_text)
