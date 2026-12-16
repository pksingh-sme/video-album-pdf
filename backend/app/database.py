"""SQLite engine. One file under the data directory, outside the repository."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import database_path


class Base(DeclarativeBase):
    pass


def _engine():
    url = "sqlite:///" + database_path().as_posix()
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return engine


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(engine)
    _add_column_if_missing("moments", "caption_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("moments", "essay_title", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("moments", "essay_body", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("moments", "story_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("moments", "title_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("moments", "comparison_note", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("storybooks", "subtitle", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("storybooks", "closing", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("storybooks", "writing_style", "TEXT NOT NULL DEFAULT 'essay'")
    _add_column_if_missing("storybooks", "writing_length", "TEXT NOT NULL DEFAULT 'detailed'")
    _add_column_if_missing("storybooks", "title_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("storybooks", "subtitle_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("storybooks", "intro_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("storybooks", "closing_locked", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing("storybooks", "details_state", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing("storybooks", "details_note", "TEXT NOT NULL DEFAULT ''")


def _add_column_if_missing(table: str, column: str, declaration: str) -> None:
    with engine.begin() as connection:
        found = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
        names = {row[1] for row in found}
        if column not in names:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
