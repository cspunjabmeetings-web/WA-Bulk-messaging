"""Database setup (SQLite via SQLAlchemy 2.x)."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False, "timeout": 30},
    future=True,
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - driver hook
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app import models  # noqa: F401  (register models)

    if _schema_change_needed():
        backup_database("before-update")
    Base.metadata.create_all(engine)
    _add_missing_columns()


def _schema_change_needed() -> bool:
    """True when this code will add a table or a column to an existing database."""
    from sqlalchemy import inspect

    db_file = settings.data_dir / "portal.db"
    if not db_file.exists() or db_file.stat().st_size == 0:
        return False
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if not tables:
        return False
    if any(t not in tables for t in Base.metadata.tables):
        return True
    for table, columns in _NEW_COLUMNS.items():
        if table in tables:
            have = {c["name"] for c in insp.get_columns(table)}
            if any(name not in have for name in columns):
                return True
    return False


def backup_database(reason: str = "manual") -> Path | None:
    """Consistent copy of portal.db (SQLite backup API, safe while the portal runs) in data/backups/."""
    import sqlite3
    from datetime import datetime

    src = settings.data_dir / "portal.db"
    if not src.exists():
        return None
    folder = settings.data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"portal-{datetime.now():%Y-%m-%d_%H%M%S}-{reason}.db"
    s, d = sqlite3.connect(src), sqlite3.connect(dest)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    return dest


# Columns added after a table already existed (create_all never changes an existing table).
_NEW_COLUMNS = {
    "study_plans": {
        "exam_date": "DATE",
        "number_saved": "BOOLEAN NOT NULL DEFAULT 0",
        "number_saved_at": "DATETIME",
    },
}


def _add_missing_columns() -> None:
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table, columns in _NEW_COLUMNS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
