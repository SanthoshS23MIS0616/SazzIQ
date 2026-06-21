"""
FastAPI backend for the PYQ system.

Run locally with:
    uvicorn main:app --reload --port 8000

Then open http://localhost:8000/docs for interactive API docs (FastAPI
generates this automatically — useful for testing endpoints by hand
before the frontend is wired up).
"""

import os
import shutil
from typing import Optional, List
from fastapi import FastAPI, Depends, UploadFile, File, HTTPException, Form
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import or_

import models
from database import engine, get_db, Base
from services.ocr_pipeline import process_paper
from services.topic_matcher import TopicMatcher, cluster_duplicate_questions
from services.syllabus_parser import parse_syllabus_pdf

Base.metadata.create_all(bind=engine)

app = FastAPI(title="VIT PYQ System")

# Wide-open CORS since this is a local prototype talking to a static
# frontend file. Tighten this (specific origin list) before deploying
# anywhere public.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

matcher = TopicMatcher()


# ---------- Subjects ----------

@app.post("/subjects")
def create_subject(name: str = Form(...), code: Optional[str] = Form(None), db: Session = Depends(get_db)):
    existing = db.query(models.Subject).filter(models.Subject.name.ilike(name)).first()
    if existing:
        return {"id": existing.id, "name": existing.name, "code": existing.code, "already_existed": True}
    subject = models.Subject(name=name, code=code)
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return {"id": subject.id, "name": subject.name, "code": subject.code, "already_existed": False}


@app.get("/subjects")
def search_subjects(q: str = "", db: Session = Depends(get_db)):
    """Powers the subject search box. Empty query returns everything."""
    query = db.query(models.Subject)
    if q:
        query = query.filter(models.Subject.name.ilike(f"%{q}%"))
    subjects = query.all()
    return [{"id": s.id, "name": s.name, "code": s.code} for s in subjects]


# ---------- Syllabus ----------

@app.post("/subjects/{subject_id}/syllabus")
def upload_syllabus(subject_id: int, modules: List[dict], db: Session = Depends(get_db)):
    """
    modules: [{"module_number": 1, "title": "Intro to DBMS", "topics_raw": "ER model, relational model, keys..."}, ...]

    NOTE: this expects already-extracted text per module, not a raw
    PDF — syllabus PDFs vary wildly in layout (tables, multi-column),
    so plugging in real PDF text extraction (pdfplumber works well for
    text-based syllabus PDFs) is a good next increment rather than
    something to guess at blind here.
    """
    subject = db.query(models.Subject).get(subject_id)
    if not subject:
        raise HTTPException(404, "Subject not found")

    created = []
    for m in modules:
        mod = models.SyllabusModule(
            subject_id=subject_id,
            module_number=m["module_number"],
            title=m["title"],
            topics_raw=m["topics_raw"],
        )
        db.add(mod)
        created.append(mod)
    db.commit()
    return {"created": len(created)}


@app.get("/subjects/{subject_id}/syllabus")
def get_syllabus(subject_id: int, db: Session = Depends(get_db)):
    """Lists the modules on file for a subject — what the frontend's module dropdown reads from."""
    modules = (
        db.query(models.SyllabusModule)
        .filter(models.SyllabusModule.subject_id == subject_id)
        .order_by(models.SyllabusModule.module_number)
        .all()
    )
    return [{"id": m.id, "module_number": m.module_number, "title": m.title} for m in modules]


@app.post("/subjects/{subject_id}/syllabus/upload-pdf")
def upload_syllabus_pdf(subject_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Upload the actual syllabus PDF (the standard VIT course-page export)
    instead of typing module text by hand. Parses 'Module N: <title>'
    headers and auto-creates one SyllabusModule row per module.

    If the PDF doesn't follow the standard module-header format, this
    returns 0 modules created -- fall back to POST /subjects/{id}/syllabus
    with manually typed module text in that case.
    """
    subject = db.query(models.Subject).get(subject_id)
    if not subject:
        raise HTTPException(404, "Subject not found")

    tmp_path = os.path.join(UPLOAD_DIR, f"syllabus_{subject_id}_{file.filename}")
    with open(tmp_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    try:
        modules = parse_syllabus_pdf(tmp_path)
    except Exception as e:
        raise HTTPException(500, f"Syllabus PDF parsing failed: {e}")

    if not modules:
        return {
            "created": 0,
            "warning": "No 'Module N' headers detected in this PDF. "
                       "Use POST /subjects/{id}/syllabus with manually typed module text instead.",
        }

    # Replace any existing modules for this subject rather than appending,
    # so re-uploading a corrected syllabus doesn't create duplicates.
    db.query(models.SyllabusModule).filter(models.SyllabusModule.subject_id == subject_id).delete()

    created = []
    for m in modules:
        mod = models.SyllabusModule(
            subject_id=subject_id,
            module_number=m["module_number"],
            title=m["title"],
            topics_raw=m["topics_raw"],
        )
        db.add(mod)
        created.append(mod)
    db.commit()

    return {"created": len(created), "modules": [{"module_number": m["module_number"], "title": m["title"]} for m in modules]}


# ---------- Question papers ----------

@app.post("/papers/upload")
def upload_paper(
    subject_id: int = Form(...),
    exam_type: str = Form(...),  # "CAT1" | "CAT2" | "FAT"
    year: Optional[int] = Form(None),
    source: Optional[str] = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """
    Accepts a scanned paper (image or PDF), OCRs it, chunks it into
    individual questions, and stores everything. This is the endpoint
    your Telegram-channel ingestion script would call once per file.
    """
    subject = db.query(models.Subject).get(subject_id)
    if not subject:
        raise HTTPException(404, "Subject not found")

    file_path = os.path.join(UPLOAD_DIR, file.filename)
    with open(file_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    try:
        result = process_paper(file_path)
    except Exception as e:
        raise HTTPException(500, f"OCR/chunking failed: {e}")

    paper = models.QuestionPaper(
        subject_id=subject_id,
        exam_type=exam_type,
        year=year,
        source=source,
        file_path=file_path,
        raw_text=result["raw_text"],
    )
    db.add(paper)
    db.commit()
    db.refresh(paper)

    for q in result["questions"]:
        db.add(models.Question(
            paper_id=paper.id,
            text=q["text"],
            marks=q["marks"],
            module_guess=q["module_guess"],
        ))
    db.commit()

    return {
        "paper_id": paper.id,
        "questions_extracted": len(result["questions"]),
        "questions": result["questions"],
    }


@app.get("/papers")
def list_papers(subject_id: int, exam_type: Optional[str] = None, db: Session = Depends(get_db)):
    """Mode 2 from the plan: filter straight to CAT1 / CAT2 / FAT, no syllabus needed."""
    query = db.query(models.QuestionPaper).filter(models.QuestionPaper.subject_id == subject_id)
    if exam_type:
        query = query.filter(models.QuestionPaper.exam_type == exam_type)
    papers = query.all()

    output = []
    for p in papers:
        output.append({
            "paper_id": p.id,
            "exam_type": p.exam_type,
            "year": p.year,
            "source": p.source,
            "questions": [{"id": q.id, "text": q.text, "marks": q.marks, "module_guess": q.module_guess} for q in p.questions],
        })
    return output


# ---------- Topic / importance features ----------

@app.get("/subjects/{subject_id}/topic-search")
def topic_search(subject_id: int, query: str, db: Session = Depends(get_db)):
    """
    Mode 3 from the plan: student types a topic, gets back every past
    question that matches it, ranked by relevance.
    """
    questions = (
        db.query(models.Question)
        .join(models.QuestionPaper)
        .filter(models.QuestionPaper.subject_id == subject_id)
        .all()
    )
    q_dicts = [{"id": q.id, "text": q.text, "marks": q.marks} for q in questions]
    results = matcher.search_by_topic(query, q_dicts)
    return results


@app.get("/subjects/{subject_id}/important-questions")
def important_questions(
    subject_id: int,
    exam_type: Optional[str] = None,
    module_number: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """
    Groups near-duplicate questions across years/papers and ranks by
    recurrence — the actual 'important questions' feature.
    """
    query = (
        db.query(models.Question, models.QuestionPaper)
        .join(models.QuestionPaper)
        .filter(models.QuestionPaper.subject_id == subject_id)
    )
    if exam_type:
        query = query.filter(models.QuestionPaper.exam_type == exam_type)
    if module_number is not None:
        query = query.filter(models.Question.module_guess == module_number)

    rows = query.all()
    q_dicts = [
        {"id": q.id, "text": q.text, "year": paper.year, "exam_type": paper.exam_type}
        for q, paper in rows
    ]
    groups = cluster_duplicate_questions(q_dicts)
    return groups


@app.post("/subjects/{subject_id}/match-syllabus")
def match_syllabus(subject_id: int, db: Session = Depends(get_db)):
    """
    Mode 1 from the plan: run every stored question for this subject
    against the uploaded syllabus modules, and persist the mapping.
    Call this once after a syllabus upload (or new papers come in).
    """
    modules = db.query(models.SyllabusModule).filter(models.SyllabusModule.subject_id == subject_id).all()
    if not modules:
        raise HTTPException(400, "No syllabus uploaded for this subject yet")

    questions = (
        db.query(models.Question)
        .join(models.QuestionPaper)
        .filter(models.QuestionPaper.subject_id == subject_id)
        .all()
    )

    topic_dicts = [{"id": m.id, "label": f"{m.title} {m.topics_raw}"} for m in modules]
    question_dicts = [{"id": q.id, "text": q.text} for q in questions]

    matches = matcher.match_questions_to_topics(question_dicts, topic_dicts)

    # Clear old mappings for this subject's questions before writing fresh ones
    question_ids = [q.id for q in questions]
    if question_ids:
        db.query(models.QuestionTopicMap).filter(models.QuestionTopicMap.question_id.in_(question_ids)).delete(synchronize_session=False)

    for m in matches:
        db.add(models.QuestionTopicMap(
            question_id=m["question_id"],
            module_id=m["topic_id"],
            confidence=m["confidence"],
        ))
    db.commit()

    return {"matched": len(matches), "total_questions": len(questions)}


@app.get("/subjects/{subject_id}/modules/{module_id}/questions")
def questions_for_module(subject_id: int, module_id: int, db: Session = Depends(get_db)):
    """Once match-syllabus has run, this answers: 'what's been asked from Module 3?'"""
    links = (
        db.query(models.QuestionTopicMap, models.Question)
        .join(models.Question)
        .filter(models.QuestionTopicMap.module_id == module_id)
        .order_by(models.QuestionTopicMap.confidence.desc())
        .all()
    )
    return [
        {"question_id": q.id, "text": q.text, "marks": q.marks, "confidence": link.confidence}
        for link, q in links
    ]
