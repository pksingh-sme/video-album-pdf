"""Small key/value settings stored beside the library database."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Setting

DEFAULTS = {
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "gemma3:270m",
    "vision_model": "",
    "writer_model": "",
    "qsv_tested": "0",
    "qsv_available": "0",
    "qsv_detail": "",
    "qsv_thumbs": "1",
}


def get_setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    if row is None:
        return DEFAULTS.get(key, "")
    return row.value


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def all_settings(db: Session) -> dict[str, str]:
    stored = {row.key: row.value for row in db.scalars(select(Setting)).all()}
    merged = dict(DEFAULTS)
    merged.update(stored)
    return merged
