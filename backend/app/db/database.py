from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


def normalize_postgres_url(url: str) -> str:
    """Normalize a PostgreSQL URL to use the psycopg (v3) driver."""
    if not url:
        raise ValueError("DATABASE_URL must be set to a PostgreSQL connection string.")
    if url.startswith("sqlite"):
        raise ValueError("SQLite is no longer supported; configure a PostgreSQL DATABASE_URL.")
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


db_url = normalize_postgres_url(settings.DATABASE_URL)

engine = create_engine(
    db_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
