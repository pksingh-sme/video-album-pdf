"""Persist storybook projects and run one analysis at a time."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import data_dir
from app.database import SessionLocal
from app.models import Job, Moment, StoryExport, Storybook, Video, utcnow
from app.services.analyze import SAMPLER_ID, AnalysisCancelled, FrameRecord, analyze_file, apply_highlight_count
from app.services.jobs import acquire_job, job_should_stop
from app.services.pdfbook import PdfMoment, PdfSpec, render_story_pdf
from app.services.story_ai import latest_narrative, readings_for

log = logging.getLogger("videoalbum.story")

TEMPLATES = {"cinematic", "travel", "minimal", "contact"}
PAGE_SIZES = {"a4-portrait", "a4-landscape"}
QUALITIES = {"screen", "print"}
PROFILES = {"quick", "balanced", "detailed"}


def story_dir(storybook_id: int) -> Path:
    path = data_dir() / "storybooks" / str(storybook_id)
    path.mkdir(parents=True, exist_ok=True)
    (path / "frames").mkdir(parents=True, exist_ok=True)
    (path / "exports").mkdir(parents=True, exist_ok=True)
    return path


def serialize_moment(moment: Moment, reading=None) -> dict:
    try:
        reasons = json.loads(moment.reasons or "[]")
    except json.JSONDecodeError:
        reasons = []
    return {
        "id": moment.id,
        "storybook_id": moment.storybook_id,
        "timestamp": moment.timestamp,
        "scene_index": moment.scene_index,
        "width": moment.width,
        "height": moment.height,
        "sharpness": moment.sharpness,
        "brightness": moment.brightness,
        "scene_change": bool(moment.scene_change),
        "reasons": reasons,
        "group_size": moment.group_size,
        "score": moment.score,
        "selected": bool(moment.selected),
        "position": moment.position,
        "caption": moment.caption or "",
        "caption_locked": bool(getattr(moment, "caption_locked", False)),
        "essay_title": getattr(moment, "essay_title", "") or "",
        "essay_body": getattr(moment, "essay_body", "") or "",
        "title_locked": bool(getattr(moment, "title_locked", False)),
        "story_locked": bool(getattr(moment, "story_locked", False)),
        "comparison_note": getattr(moment, "comparison_note", "") or "",
        "is_cover": bool(moment.is_cover),
        "image_url": f"/api/moments/{moment.id}/image",
        "reading": None
        if reading is None
        else {
            "source": reading.source,
            "model": reading.model or "",
            "subject": reading.subject,
            "summary": reading.summary,
            "confidence": reading.confidence,
        },
    }


def serialize_storybook(db: Session, book: Storybook) -> dict:
    video = db.get(Video, book.video_id)
    moments = db.scalars(select(Moment).where(Moment.storybook_id == book.id).order_by(Moment.position, Moment.id)).all()
    reading_map = readings_for(db, [moment.id for moment in moments])
    narrative = latest_narrative(db, book.id)
    missing = video is None or not Path(video.path).is_file()
    return {
        "id": book.id,
        "video_id": book.video_id,
        "video_title": video.title if video else "Missing video",
        "video_missing": missing,
        "duration": video.duration if video else 0,
        "width": video.width if video else 0,
        "height": video.height if video else 0,
        "filename": video.filename if video else "",
        "taken_at": video.taken_at.isoformat() if video and video.taken_at else None,
        "title": book.title,
        "subtitle": getattr(book, "subtitle", "") or "",
        "description": book.description or "",
        "closing": getattr(book, "closing", "") or "",
        "writing_style": getattr(book, "writing_style", "") or "essay",
        "writing_length": getattr(book, "writing_length", "") or "detailed",
        "title_locked": bool(getattr(book, "title_locked", False)),
        "subtitle_locked": bool(getattr(book, "subtitle_locked", False)),
        "intro_locked": bool(getattr(book, "intro_locked", False)),
        "closing_locked": bool(getattr(book, "closing_locked", False)),
        "details_state": getattr(book, "details_state", "") or "",
        "details_note": getattr(book, "details_note", "") or "",
        "template": book.template,
        "page_size": book.page_size,
        "quality": book.quality,
        "highlight_count": book.highlight_count,
        "profile": book.profile,
        "status": book.status,
        "duplicates_removed": book.duplicates_removed,
        "sample_count": book.sample_count,
        "analysis_note": book.analysis_note or "",
        "moments": [serialize_moment(moment, reading_map.get(moment.id)) for moment in moments],
        "narrative": None
        if narrative is None
        else {
            "source": narrative.source,
            "model": narrative.model,
            "note": narrative.note,
            "text": narrative.text,
            "chapters": json.loads(narrative.chapters or "[]"),
        },
        "updated_at": book.updated_at.isoformat() if book.updated_at else "",
    }


def create_storybook(db: Session, video: Video, title: str, profile: str, highlight_count: int) -> Storybook:
    book = Storybook(
        video_id=video.id,
        title=title.strip() or video.title,
        profile=profile if profile in PROFILES else "balanced",
        highlight_count=max(1, min(highlight_count, 40)),
        status="draft",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(book)
    db.commit()
    db.refresh(book)
    story_dir(book.id)
    return book


def start_analysis(db: Session, book: Storybook):
    video = db.get(Video, book.video_id)
    if video is None or not Path(video.path).is_file():
        raise FileNotFoundError(book.video_id)
    job = acquire_job(db, kind="analyze", message="Reading the video")
    book.status = "analyzing"
    book.updated_at = utcnow()
    db.commit()
    threading.Thread(
        target=_run_analysis,
        args=(book.id, job.id),
        name=f"story-{book.id}",
        daemon=True,
    ).start()
    return job


def _run_analysis(storybook_id: int, job_id: str) -> None:
    db = SessionLocal()
    try:
        book = db.get(Storybook, storybook_id)
        video = db.get(Video, book.video_id) if book else None
        if book is None or video is None:
            _finish_job(db, job_id, "error", "Storybook or video is missing.")
            return
        source = Path(video.path)
        stat = source.stat()
        fingerprint = f"{stat.st_size}:{stat.st_mtime_ns}:{book.profile}:{SAMPLER_ID}"
        existing = db.scalars(select(Moment).where(Moment.storybook_id == book.id)).all()
        if book.fingerprint == fingerprint and existing:
            _reselect(db, book, video.duration or 0)
            book.status = "ready"
            book.analysis_note = "Reused the saved candidates and applied the highlight count. The video was not read again."
            book.updated_at = utcnow()
            db.commit()
            _finish_job(db, job_id, "done", "Reused the saved frames.")
            return
        if job_should_stop(db, job_id):
            _mark_cancelled(db, book, job_id)
            return
        job = db.get(Job, job_id)
        if job is not None:
            job.message = "Extracting frames"
            job.updated_at = utcnow()
            db.commit()
        frames = story_dir(book.id) / "frames"
        kept, sample_count, removed, note = analyze_file(
            source,
            frames,
            book.profile,
            book.highlight_count,
            lambda: job_should_stop(db, job_id),
        )
        _replace_moments(db, book, kept)
        book.fingerprint = fingerprint
        book.sample_count = sample_count
        book.duplicates_removed = removed
        book.analysis_note = note
        book.status = "ready"
        book.updated_at = utcnow()
        db.commit()
        _finish_job(db, job_id, "done", f"Kept {sum(1 for item in kept if item.selected)} highlights from {sample_count} samples.")
    except AnalysisCancelled:
        db.rollback()
        book = db.get(Storybook, storybook_id)
        _mark_cancelled(db, book, job_id)
    except Exception as exc:  # noqa: BLE001
        log.exception("story analysis failed")
        db.rollback()
        book = db.get(Storybook, storybook_id)
        if book is not None:
            book.status = "error"
            book.analysis_note = str(exc)[:500]
            book.updated_at = utcnow()
            db.commit()
        _finish_job(db, job_id, "error", str(exc)[:400])
    finally:
        db.close()


def _replace_moments(db: Session, book: Storybook, records: list[FrameRecord]) -> None:
    db.execute(delete(Moment).where(Moment.storybook_id == book.id))
    db.flush()
    cover_assigned = False
    for record in records:
        is_cover = record.selected and not cover_assigned
        if is_cover:
            cover_assigned = True
        db.add(
            Moment(
                storybook_id=book.id,
                timestamp=record.timestamp,
                scene_index=record.scene_index,
                image_path=record.image_path,
                width=record.width,
                height=record.height,
                phash=f"{record.phash:016x}",
                sharpness=record.sharpness,
                brightness=record.brightness,
                scene_change=record.scene_change,
                reasons=json.dumps(record.reasons),
                group_size=record.group_size,
                score=record.score,
                selected=record.selected,
                position=record.position,
                caption="",
                is_cover=is_cover,
            )
        )
    db.flush()


def _reselect(db: Session, book: Storybook, duration: float) -> None:
    moments = list(db.scalars(select(Moment).where(Moment.storybook_id == book.id)).all())
    records = [_record_from_moment(moment) for moment in moments]
    previous = {moment.id: moment.position for moment in moments}
    apply_highlight_count(records, book.highlight_count, duration)
    paired = list(zip(moments, records, strict=True))
    selected = sorted((pair for pair in paired if pair[1].selected), key=lambda pair: previous[pair[0].id])
    spare = sorted((pair for pair in paired if not pair[1].selected), key=lambda pair: previous[pair[0].id])
    for index, (moment, record) in enumerate([*selected, *spare]):
        moment.selected = record.selected
        moment.position = index
        moment.reasons = json.dumps(record.reasons)
        if not moment.selected:
            moment.is_cover = False
    chosen = [moment for moment, _record in selected]
    if chosen and not any(moment.is_cover for moment in chosen):
        chosen[0].is_cover = True
    db.flush()


def _record_from_moment(moment: Moment) -> FrameRecord:
    try:
        reasons = json.loads(moment.reasons or "[]")
    except json.JSONDecodeError:
        reasons = []
    return FrameRecord(
        timestamp=moment.timestamp,
        image_path=moment.image_path,
        width=moment.width,
        height=moment.height,
        phash=int(moment.phash or "0", 16),
        sharpness=moment.sharpness,
        brightness=moment.brightness,
        scene_index=moment.scene_index,
        scene_change=bool(moment.scene_change),
        group_size=moment.group_size,
        score=moment.score,
        reasons=reasons,
        selected=bool(moment.selected),
        position=moment.position,
    )


def update_highlight_count(db: Session, book: Storybook, count: int) -> None:
    book.highlight_count = max(1, min(count, 40))
    video = db.get(Video, book.video_id)
    _reselect(db, book, video.duration if video else 0)
    book.updated_at = utcnow()
    db.commit()


def reorder(db: Session, book: Storybook, moment_ids: list[int]) -> None:
    moments = {moment.id: moment for moment in db.scalars(select(Moment).where(Moment.storybook_id == book.id)).all()}
    for position, moment_id in enumerate(moment_ids):
        moment = moments.get(moment_id)
        if moment is not None:
            moment.position = position
    book.updated_at = utcnow()
    db.commit()


def render(db: Session, book: Storybook) -> StoryExport:
    video = db.get(Video, book.video_id)
    moments = list(
        db.scalars(
            select(Moment)
            .where(Moment.storybook_id == book.id, Moment.selected.is_(True))
            .order_by(Moment.position, Moment.id)
        ).all()
    )
    if not moments:
        raise ValueError("Select at least one frame before rendering.")
    if video is None:
        raise FileNotFoundError(book.video_id)
    taken = ""
    if video.taken_at:
        taken = video.taken_at.strftime("%b %d, %Y")
    narrative = latest_narrative(db, book.id)
    chapter_of: dict[int, str] = {}
    if narrative is not None:
        try:
            stored_chapters = json.loads(narrative.chapters or "[]")
        except json.JSONDecodeError:
            stored_chapters = []
        if not isinstance(stored_chapters, list):
            stored_chapters = []
        for chapter in stored_chapters:
            if not isinstance(chapter, dict):
                continue
            for moment_id in chapter.get("moment_ids") or []:
                chapter_of[int(moment_id)] = str(chapter.get("title") or "")
    else:
        stored_chapters = []
    spec = PdfSpec(
        title=book.title,
        subtitle=getattr(book, "subtitle", "") or "",
        description=book.description or (narrative.text if narrative else ""),
        closing=getattr(book, "closing", "") or "",
        chapters=stored_chapters,
        template=book.template if book.template in TEMPLATES else "cinematic",
        page_size=book.page_size if book.page_size in PAGE_SIZES else "a4-portrait",
        quality=book.quality if book.quality in QUALITIES else "print",
        video_title=video.title,
        filename=video.filename,
        duration=video.duration or 0,
        resolution=f"{video.width}×{video.height}" if video.width else "",
        taken_label=taken,
        moments=[_pdf_moment(moment, chapter_of.get(moment.id, "")) for moment in moments],
    )
    export = StoryExport(
        storybook_id=book.id,
        template=spec.template,
        page_size=spec.page_size,
        quality=spec.quality,
        path="",
        page_count=0,
        created_at=utcnow(),
    )
    db.add(export)
    db.flush()
    dest = story_dir(book.id) / "exports" / f"{export.id}.pdf"
    export.page_count = render_story_pdf(spec, dest)
    export.path = str(dest)
    book.updated_at = utcnow()
    db.commit()
    db.refresh(export)
    return export


def _pdf_moment(moment: Moment, chapter: str) -> PdfMoment:
    return PdfMoment(
        image_path=moment.image_path,
        width=moment.width,
        height=moment.height,
        timestamp=moment.timestamp,
        caption=moment.caption or "",
        essay_title=getattr(moment, "essay_title", "") or "",
        essay_body=getattr(moment, "essay_body", "") or "",
        scene_index=moment.scene_index,
        scene_change=bool(moment.scene_change),
        is_cover=bool(moment.is_cover),
        chapter=chapter,
        moment_id=moment.id,
    )


def delete_storybook(db: Session, book: Storybook) -> None:
    root = (data_dir() / "storybooks" / str(book.id)).resolve()
    db.delete(book)
    db.commit()
    if root.is_dir() and root.is_relative_to(data_dir().resolve()):
        for path in sorted(root.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                path.rmdir()
        root.rmdir()


def _finish_job(db: Session, job_id: str, status: str, message: str) -> None:
    job = db.get(Job, job_id)
    if job is None:
        return
    job.status = status
    job.message = message
    job.updated_at = utcnow()
    db.commit()


def _mark_cancelled(db: Session, book: Storybook | None, job_id: str) -> None:
    if book is not None:
        book.status = "draft" if not book.fingerprint else "ready"
        book.updated_at = utcnow()
        db.commit()
    _finish_job(db, job_id, "cancelled", "Analysis cancelled.")


def safe_image(moment: Moment) -> Path:
    path = Path(moment.image_path)
    root = (data_dir() / "storybooks").resolve()
    resolved = path.resolve()
    if not resolved.is_file() or not resolved.is_relative_to(root):
        raise FileNotFoundError(path)
    return resolved


def safe_export(export: StoryExport) -> Path:
    path = Path(export.path).resolve()
    root = (data_dir() / "storybooks").resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise FileNotFoundError(export.path)
    return path


def taken_label(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.strftime("%b %d, %Y")
