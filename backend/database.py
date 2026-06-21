"""
Database connection. SQLite by default — change DATABASE_URL to a
Postgres connection string when you move off your laptop, e.g.:

    DATABASE_URL = "postgresql://user:password@localhost/pyq_db"

Nothing else in the codebase needs to change for that swap.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

DATABASE_URL = "sqlite:///./pyq.db"

engine = create_engine(
    DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """FastAPI dependency: yields a DB session, closes it after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
