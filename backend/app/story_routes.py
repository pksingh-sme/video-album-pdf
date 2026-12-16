"""Storybook studio API. Generated files stay in the data directory."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Moment, Storybook, Video, utcnow
from app.schemas import JobOut
from app.services.jobs import ImportBusy, request_cancel
from app.services.story_ai import reread_moment, start_book_details, start_narration
from app.services.story_writer import LENGTHS, STYLES, approve_book_details, start_rewrite, update_chapter
from app.services.story_service import (
    PAGE_SIZES,
    PROFILES,
    QUALITIES,
    TEMPLATES,
    create_storybook,
    delete_storybook,
    render,
    reorder,
    safe_export,
    safe_image,
    serialize_storybook,
    start_analysis,
    update_highlight_count,
)

router = APIRouter(prefix="/api")


class StoryIn(BaseModel):
    video_id: int
    title: str = ""
    profile: str = "balanced"
    highlight_count: int = Field(default=10, ge=1, le=40)


class StoryPatch(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    description: str | None = None
    closing: str | None = None
    writing_style: str | None = None
    writing_length: str | None = None
    title_locked: bool | None = None
    subtitle_locked: bool | None = None
    intro_locked: bool | None = None
    closing_locked: bool | None = None
    template: str | None = None
    page_size: str | None = None
    quality: str | None = None
    highlight_count: int | None = Field(default=None, ge=1, le=40)
    profile: str | None = None


class MomentPatch(BaseModel):
    caption: str | None = None
    caption_locked: bool | None = None
    essay_title: str | None = None
    essay_body: str | None = None
    title_locked: bool | None = None
    story_locked: bool | None = None
    selected: bool | None = None
    is_cover: bool | None = None


class RewriteIn(BaseModel):
    moment_id: int | None = None
    chapter_index: int | None = None


class DetailsIn(BaseModel):
    read_if_missing: bool = False
    fields: list[str] | None = None


class ChapterPatch(BaseModel):
    title: str | None = None
    opening: str | None = None
    locked: bool | None = None


class ReorderIn(BaseModel):
    moment_ids: list[int]


def _job_out(job) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        total=job.total,
        done=job.done,
        skipped=job.skipped,
        failed=job.failed,
        message=job.message or "",
    )


@router.get("/storybooks")
def list_storybooks(db: Session = Depends(get_db)) -> list[dict]:
    books = db.scalars(select(Storybook).order_by(Storybook.updated_at.desc())).all()
    return [serialize_storybook(db, book) for book in books]


@router.post("/storybooks")
def post_storybook(body: StoryIn, db: Session = Depends(get_db)) -> dict:
    video = db.get(Video, body.video_id)
    if video is None:
        raise HTTPException(404, "Video not found.")
    if body.profile not in PROFILES:
        raise HTTPException(400, "Profile must be quick, balanced, or detailed.")
    book = create_storybook(db, video, body.title, body.profile, body.highlight_count)
    return serialize_storybook(db, book)


@router.get("/storybooks/{storybook_id}")
def get_storybook(storybook_id: int, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    return serialize_storybook(db, book)


@router.patch("/storybooks/{storybook_id}")
def patch_storybook(storybook_id: int, body: StoryPatch, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(400, "Title cannot be empty.")
        book.title = title
        book.title_locked = True
    if body.subtitle is not None:
        book.subtitle = body.subtitle.strip()
        book.subtitle_locked = True
    if body.description is not None:
        book.description = body.description.strip()
        book.intro_locked = True
    if body.closing is not None:
        book.closing = body.closing.strip()
        book.closing_locked = True
    if body.writing_style is not None:
        if body.writing_style not in STYLES:
            raise HTTPException(400, "Unknown writing style.")
        book.writing_style = body.writing_style
    if body.writing_length is not None:
        if body.writing_length not in LENGTHS:
            raise HTTPException(400, "Writing length must be concise, standard, or detailed.")
        book.writing_length = body.writing_length
    if body.title_locked is not None:
        book.title_locked = body.title_locked
    if body.subtitle_locked is not None:
        book.subtitle_locked = body.subtitle_locked
    if body.intro_locked is not None:
        book.intro_locked = body.intro_locked
    if body.closing_locked is not None:
        book.closing_locked = body.closing_locked
    if body.template is not None:
        if body.template not in TEMPLATES:
            raise HTTPException(400, "Unknown template.")
        book.template = body.template
    if body.page_size is not None:
        if body.page_size not in PAGE_SIZES:
            raise HTTPException(400, "Page size must be a4-portrait or a4-landscape.")
        book.page_size = body.page_size
    if body.quality is not None:
        if body.quality not in QUALITIES:
            raise HTTPException(400, "Quality must be screen or print.")
        book.quality = body.quality
    if body.profile is not None:
        if body.profile not in PROFILES:
            raise HTTPException(400, "Profile must be quick, balanced, or detailed.")
        book.profile = body.profile
    book.updated_at = utcnow()
    db.commit()
    if body.highlight_count is not None:
        update_highlight_count(db, book, body.highlight_count)
    else:
        db.commit()
    db.refresh(book)
    return serialize_storybook(db, book)


@router.delete("/storybooks/{storybook_id}")
def remove_storybook(storybook_id: int, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    delete_storybook(db, book)
    return {"removed": True}


@router.post("/storybooks/{storybook_id}/analyze", response_model=JobOut)
def analyze(storybook_id: int, db: Session = Depends(get_db)) -> JobOut:
    book = _book_or_404(db, storybook_id)
    try:
        job = start_analysis(db, book)
    except FileNotFoundError:
        raise HTTPException(404, "The video file is no longer at its imported path.") from None
    except ImportBusy:
        raise HTTPException(409, "Another import or analysis is already running.") from None
    return _job_out(job)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> JobOut:
    job = request_cancel(db, job_id)
    if job is None:
        raise HTTPException(404, "Job not found.")
    return _job_out(job)


@router.patch("/moments/{moment_id}")
def patch_moment(moment_id: int, body: MomentPatch, db: Session = Depends(get_db)) -> dict:
    moment = db.get(Moment, moment_id)
    if moment is None:
        raise HTTPException(404, "Moment not found.")
    if body.caption is not None:
        moment.caption = body.caption.strip()
        moment.caption_locked = True
    if body.essay_title is not None:
        moment.essay_title = body.essay_title.strip()
        moment.title_locked = True
    if body.essay_body is not None:
        moment.essay_body = body.essay_body.strip()
        moment.story_locked = True
    if body.caption_locked is not None:
        moment.caption_locked = body.caption_locked
    if body.title_locked is not None:
        moment.title_locked = body.title_locked
    if body.story_locked is not None:
        moment.story_locked = body.story_locked
    if body.selected is not None:
        moment.selected = body.selected
        if not body.selected and moment.is_cover:
            moment.is_cover = False
    if body.is_cover:
        siblings = db.scalars(select(Moment).where(Moment.storybook_id == moment.storybook_id)).all()
        for sibling in siblings:
            sibling.is_cover = sibling.id == moment.id
        moment.selected = True
    book = db.get(Storybook, moment.storybook_id)
    if book is not None:
        book.updated_at = utcnow()
    db.commit()
    db.refresh(moment)
    return serialize_storybook(db, db.get(Storybook, moment.storybook_id))


@router.post("/storybooks/{storybook_id}/reorder")
def post_reorder(storybook_id: int, body: ReorderIn, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    reorder(db, book, body.moment_ids)
    return serialize_storybook(db, book)


@router.post("/moments/{moment_id}/reread")
def reread(moment_id: int, db: Session = Depends(get_db)) -> dict:
    moment = db.get(Moment, moment_id)
    if moment is None:
        raise HTTPException(404, "Moment not found.")
    try:
        reread_moment(db, moment)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(502, str(exc)[:400]) from exc
    return serialize_storybook(db, db.get(Storybook, moment.storybook_id))


@router.get("/moments/{moment_id}/image")
def moment_image(moment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    moment = db.get(Moment, moment_id)
    if moment is None:
        raise HTTPException(404, "Moment not found.")
    try:
        path = safe_image(moment)
    except FileNotFoundError:
        raise HTTPException(404, "Frame file is missing.") from None
    return FileResponse(path, media_type="image/jpeg")


@router.post("/storybooks/{storybook_id}/details", response_model=JobOut)
def book_details(storybook_id: int, body: DetailsIn, db: Session = Depends(get_db)) -> JobOut:
    book = _book_or_404(db, storybook_id)
    allowed = {"title", "subtitle", "introduction", "closing"}
    if body.fields is not None and (not body.fields or set(body.fields) - allowed):
        raise HTTPException(400, "Book details fields must be title, subtitle, introduction, or closing.")
    try:
        job = start_book_details(db, book, read_if_missing=body.read_if_missing, only=body.fields)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ImportBusy:
        raise HTTPException(409, "Another import or analysis is already running.") from None
    return _job_out(job)


@router.post("/storybooks/{storybook_id}/details/approve")
def approve_details(storybook_id: int, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    try:
        approve_book_details(book)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return serialize_storybook(db, book)


@router.post("/storybooks/{storybook_id}/narrate", response_model=JobOut)
def narrate(storybook_id: int, db: Session = Depends(get_db)) -> JobOut:
    book = _book_or_404(db, storybook_id)
    try:
        job = start_narration(db, book)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ImportBusy:
        raise HTTPException(409, "Another import or analysis is already running.") from None
    return _job_out(job)


@router.post("/storybooks/{storybook_id}/rewrite", response_model=JobOut)
def rewrite(storybook_id: int, body: RewriteIn, db: Session = Depends(get_db)) -> JobOut:
    book = _book_or_404(db, storybook_id)
    try:
        job = start_rewrite(db, book, moment_id=body.moment_id, chapter_index=body.chapter_index)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ImportBusy:
        raise HTTPException(409, "Another import or analysis is already running.") from None
    return _job_out(job)


@router.patch("/storybooks/{storybook_id}/chapters/{chapter_index}")
def patch_chapter(storybook_id: int, chapter_index: int, body: ChapterPatch, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    try:
        update_chapter(db, book, chapter_index, title=body.title, opening=body.opening, locked=body.locked)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return serialize_storybook(db, book)


@router.post("/storybooks/{storybook_id}/render")
def post_render(storybook_id: int, db: Session = Depends(get_db)) -> dict:
    book = _book_or_404(db, storybook_id)
    try:
        export = render(db, book)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError:
        raise HTTPException(404, "The source video is missing.") from None
    return {
        "id": export.id,
        "storybook_id": export.storybook_id,
        "template": export.template,
        "page_size": export.page_size,
        "quality": export.quality,
        "page_count": export.page_count,
        "file_url": f"/api/exports/{export.id}/file",
    }


@router.get("/exports/{export_id}/file")
def export_file(export_id: int, download: bool = False, db: Session = Depends(get_db)) -> FileResponse:
    from app.models import StoryExport

    export = db.get(StoryExport, export_id)
    if export is None:
        raise HTTPException(404, "Export not found.")
    try:
        path = safe_export(export)
    except FileNotFoundError:
        raise HTTPException(404, "PDF file is missing.") from None
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=path.name,
        content_disposition_type=disposition,
    )


def _book_or_404(db: Session, storybook_id: int) -> Storybook:
    book = db.get(Storybook, storybook_id)
    if book is None:
        raise HTTPException(404, "Storybook not found.")
    return book
