"""
Database schema for the PYQ (Previous Year Question) system.

Design notes:
- SQLite is used here so the whole thing runs with zero setup. Swap the
  connection string in database.py for a Postgres URL when you're ready
  to scale (the SQLAlchemy models below don't need to change).
- exam_type is a plain string field rather than a hardcoded enum so you
  can add a 4th test type later without a migration headache.
"""

from sqlalchemy import (
    Column, Integer, String, Text, ForeignKey, DateTime, Float
)
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base


class Subject(Base):
    """A course/subject, e.g. 'Database Management Systems'."""
    __tablename__ = "subjects"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    code = Column(String, nullable=True)  # e.g. "CSE2005"

    modules = relationship("SyllabusModule", back_populates="subject", cascade="all, delete-orphan")
    papers = relationship("QuestionPaper", back_populates="subject", cascade="all, delete-orphan")


class SyllabusModule(Base):
    """One module/unit from an uploaded syllabus (e.g. Module 3 of 7)."""
    __tablename__ = "syllabus_modules"

    id = Column(Integer, primary_key=True, index=True)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=False)
    module_number = Column(Integer, nullable=False)
    title = Column(String, nullable=False)
    topics_raw = Column(Text, nullable=False)  # raw syllabus text for this module, used for matching

    subject = relationship("Subject", back_populates="modules")


class QuestionPaper(Base):
    """One scanned previous-year paper, before it's split into questions."""
    __tablename__ = "question_papers"

    id = Column(Integer, primary_key=True, index=True)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=False)
    exam_type = Column(String, nullable=False)  # "CAT1" | "CAT2" | "FAT"
    year = Column(Integer, nullable=True)
    source = Column(String, nullable=True)  # which Telegram channel / bank it came from
    file_path = Column(String, nullable=True)  # where the raw scan is stored
    raw_text = Column(Text, nullable=True)  # full OCR output, kept for re-processing later
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    subject = relationship("Subject", back_populates="papers")
    questions = relationship("Question", back_populates="paper", cascade="all, delete-orphan")


class Question(Base):
    """A single question, chunked out of a QuestionPaper."""
    __tablename__ = "questions"

    id = Column(Integer, primary_key=True, index=True)
    paper_id = Column(Integer, ForeignKey("question_papers.id"), nullable=False)
    text = Column(Text, nullable=False)
    marks = Column(Integer, nullable=True)
    module_guess = Column(Integer, nullable=True)  # which module this likely belongs to, if known

    paper = relationship("QuestionPaper", back_populates="questions")
    topic_links = relationship("QuestionTopicMap", back_populates="question", cascade="all, delete-orphan")


class QuestionTopicMap(Base):
    """
    Links a Question to a syllabus module/topic with a confidence score.
    This is the table the 'important topic' search reads from.
    """
    __tablename__ = "question_topic_map"

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=False)
    module_id = Column(Integer, ForeignKey("syllabus_modules.id"), nullable=True)
    topic_label = Column(String, nullable=True)  # free-text topic, used when there's no syllabus yet
    confidence = Column(Float, default=0.0)  # 0-1 similarity score from the matcher

    question = relationship("Question", back_populates="topic_links")
