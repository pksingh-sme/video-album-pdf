"""Background folder import. One job at a time."""

from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Job, utcnow
from app.services.library import ingest_file, list_videos

log = logging.getLogger("videoalbum.jobs")
_lock = threading.Lock()


class ImportBusy(RuntimeError):
    pass


def release_orphaned_jobs() -> int:
    """Close jobs left running when the API process stopped. This process has not started one yet."""
    db = SessionLocal()
    try:
        rows = db.scalars(select(Job).where(Job.status.in_(("queued", "running")))).all()
        for job in rows:
            job.status = "error"
            job.message = "The server stopped before this finished. Start it again."
            job.updated_at = utcnow()
        db.commit()
        return len(rows)
    finally:
        db.close()


def acquire_job(db: Session, *, kind: str, message: str) -> Job:
    """One import or analysis at a time. FFmpeg stays single-threaded on this machine."""
    with _lock:
        active = db.scalars(select(Job).where(Job.status.in_(("queued", "running")))).first()
        if active:
            raise ImportBusy(active.id)
        job = Job(
            id=uuid.uuid4().hex,
            kind=kind,
            status="running",
            message=message,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job


def job_should_stop(db: Session, job_id: str) -> bool:
    job = db.get(Job, job_id)
    if job is None:
        return True
    db.refresh(job)
    return job.status in {"cancel_requested", "cancelled"}


def request_cancel(db: Session, job_id: str) -> Job | None:
    job = db.get(Job, job_id)
    if job is None:
        return None
    if job.status == "running":
        job.status = "cancel_requested"
        job.updated_at = utcnow()
        db.commit()
    return job


def start_import(db: Session, folder: str) -> Job:
    root = Path(folder)
    if not root.is_dir():
        raise FileNotFoundError(folder)
    job = acquire_job(db, kind="import", message="Scanning folder")
    threading.Thread(target=_run_import, args=(job.id, str(root)), name=f"import-{job.id[:8]}", daemon=True).start()
    return job


def _run_import(job_id: str, folder: str) -> None:
    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        if job is None:
            return
        files = list_videos(Path(folder))
        job.total = len(files)
        job.message = f"Found {len(files)} video file(s)"
        job.updated_at = utcnow()
        db.commit()
        for path in files:
            try:
                result = ingest_file(db, path)
                job = db.get(Job, job_id)
                if result == "added":
                    job.done += 1
                elif result == "skipped":
                    job.skipped += 1
                else:
                    job.failed += 1
                job.updated_at = utcnow()
                db.commit()
            except Exception as exc:  # noqa: BLE001 — one bad file must not abort the folder
                log.exception("import failed for %s", path)
                db.rollback()
                job = db.get(Job, job_id)
                job.failed += 1
                job.message = f"{path.name}: {exc}"[:400]
                job.updated_at = utcnow()
                db.commit()
        job = db.get(Job, job_id)
        job.status = "done"
        job.message = f"Added {job.done}, already in the library {job.skipped}, failed {job.failed}."
        if job.total == 0:
            job.message = "No video files found in that folder."
        job.updated_at = utcnow()
        db.commit()
    except Exception as exc:  # noqa: BLE001
        log.exception("import job crashed")
        db.rollback()
        job = db.get(Job, job_id)
        if job is not None:
            job.status = "error"
            job.message = str(exc)[:400]
            job.updated_at = utcnow()
            db.commit()
    finally:
        db.close()
