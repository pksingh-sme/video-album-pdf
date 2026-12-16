"""Local video album API. Binds to loopback only."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import data_dir
from app.database import get_db, init_db
from app.models import Album, AlbumItem, Job, Tag, Video, VideoTag
from app.schemas import (
    AlbumIn,
    AlbumOut,
    AlbumPatch,
    AlbumVideoIn,
    DescribeOut,
    ImportRequest,
    JobOut,
    OllamaStatus,
    QsvStatus,
    SettingsOut,
    SettingsPatch,
    SystemOut,
    TagIn,
    TagOut,
    VideoList,
    VideoOut,
    VideoPatch,
)
from app.services import ai, media
from app.services.jobs import ImportBusy, release_orphaned_jobs, start_import
from app.services.playback import stream_response
from app.services.library import album_out, get_or_create_tag, remove_video, serialize_video, video_query
from app.services.settings_store import all_settings, get_setting, set_setting
from app.story_routes import router as story_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("videoalbum")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    closed = release_orphaned_jobs()
    if closed:
        log.info("closed %s job(s) left running by a previous server", closed)
    log.info("library data directory: %s", data_dir())
    yield


app = FastAPI(title="Video Album", version="1.0.0", lifespan=lifespan)
app.include_router(story_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "data_dir": str(data_dir()),
        "ffmpeg": media.tool_path("ffmpeg") is not None,
        "ffprobe": media.tool_path("ffprobe") is not None,
    }


@app.get("/api/system", response_model=SystemOut)
def system(db: Session = Depends(get_db)) -> SystemOut:
    if get_setting(db, "qsv_tested") != "1":
        available, detail = media.test_qsv()
        set_setting(db, "qsv_tested", "1")
        set_setting(db, "qsv_available", "1" if available else "0")
        set_setting(db, "qsv_detail", detail)
        db.commit()
    reachable, models, configured, detail = ai.ollama_status(db)
    active_vision, vision_detail = ai.resolve_vision_model(db)
    return SystemOut(
        data_dir=str(data_dir()),
        ffmpeg_path=media.tool_path("ffmpeg"),
        ffprobe_path=media.tool_path("ffprobe"),
        ffmpeg_version=media.ffmpeg_version(),
        qsv=QsvStatus(
            available=get_setting(db, "qsv_available") == "1",
            tested=get_setting(db, "qsv_tested") == "1",
            detail=get_setting(db, "qsv_detail"),
        ),
        ollama=OllamaStatus(
            reachable=reachable,
            models=models,
            configured_model=configured,
            detail=detail,
            vision_models=ai.vision_model_names(models),
            active_vision_model=active_vision or "",
            vision_detail=vision_detail,
        ),
    )


@app.get("/api/settings", response_model=SettingsOut)
def read_settings(db: Session = Depends(get_db)) -> SettingsOut:
    values = all_settings(db)
    return SettingsOut(
        data_dir=str(data_dir()),
        ollama_url=values["ollama_url"],
        ollama_model=values["ollama_model"],
        vision_model=values.get("vision_model", ""),
        writer_model=values.get("writer_model", ""),
    )


@app.put("/api/settings", response_model=SettingsOut)
def update_settings(body: SettingsPatch, db: Session = Depends(get_db)) -> SettingsOut:
    if body.ollama_url is not None:
        url = body.ollama_url.strip().rstrip("/")
        if not url.startswith("http://127.0.0.1") and not url.startswith("http://localhost"):
            raise HTTPException(400, "Ollama URL must stay on this computer (localhost).")
        set_setting(db, "ollama_url", url)
    if body.ollama_model is not None:
        set_setting(db, "ollama_model", body.ollama_model.strip())
    if body.vision_model is not None:
        set_setting(db, "vision_model", body.vision_model.strip())
    if body.writer_model is not None:
        set_setting(db, "writer_model", body.writer_model.strip())
    db.commit()
    values = all_settings(db)
    return SettingsOut(
        data_dir=str(data_dir()),
        ollama_url=values["ollama_url"],
        ollama_model=values["ollama_model"],
        vision_model=values.get("vision_model", ""),
        writer_model=values.get("writer_model", ""),
    )


@app.post("/api/vision/test")
def vision_test(db: Session = Depends(get_db)) -> dict:
    return ai.test_vision(db)


@app.post("/api/import", response_model=JobOut)
def import_folder(body: ImportRequest, db: Session = Depends(get_db)) -> JobOut:
    try:
        job = start_import(db, body.path)
    except FileNotFoundError:
        raise HTTPException(400, "That folder does not exist.") from None
    except ImportBusy:
        raise HTTPException(409, "An import is already running.") from None
    return _job_out(job)


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def read_job(job_id: str, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Import job not found.")
    return _job_out(job)


@app.get("/api/videos", response_model=VideoList)
def list_library(
    q: str = "",
    album_id: int | None = None,
    tag_id: int | None = None,
    favorite: bool | None = None,
    sort: str = "imported",
    limit: int = Query(default=240, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> VideoList:
    stmt = video_query(db, q=q, album_id=album_id, tag_id=tag_id, favorite=favorite, sort=sort)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.scalars(stmt.offset(offset).limit(limit)).unique().all()
    return VideoList(items=[VideoOut(**serialize_video(db, row)) for row in rows], total=int(total))


@app.get("/api/videos/{video_id}", response_model=VideoOut)
def read_video(video_id: int, db: Session = Depends(get_db)) -> VideoOut:
    video = _video_or_404(db, video_id)
    return VideoOut(**serialize_video(db, video))


@app.patch("/api/videos/{video_id}", response_model=VideoOut)
def patch_video(video_id: int, body: VideoPatch, db: Session = Depends(get_db)) -> VideoOut:
    video = _video_or_404(db, video_id)
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(400, "Title cannot be empty.")
        video.title = title
    if body.description is not None:
        video.description = body.description.strip()
    if body.favorite is not None:
        video.favorite = body.favorite
    db.commit()
    db.refresh(video)
    return VideoOut(**serialize_video(db, video))


@app.delete("/api/videos/{video_id}")
def delete_video(video_id: int, db: Session = Depends(get_db)) -> dict:
    video = _video_or_404(db, video_id)
    source = video.path
    remove_video(db, video)
    db.commit()
    return {"removed": True, "source_kept": source}


@app.get("/api/videos/{video_id}/thumbnail")
def thumbnail(video_id: int, db: Session = Depends(get_db)) -> FileResponse:
    video = _video_or_404(db, video_id)
    path = _thumb_or_404(video)
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/videos/{video_id}/stream")
def stream(video_id: int, db: Session = Depends(get_db)) -> FileResponse:
    video = _video_or_404(db, video_id)
    path = Path(video.path)
    if not path.is_file():
        raise HTTPException(404, "The video file is no longer at its imported path.")
    return stream_response(video, path)


@app.post("/api/videos/{video_id}/describe", response_model=DescribeOut)
def describe(video_id: int, db: Session = Depends(get_db)) -> DescribeOut:
    video = _video_or_404(db, video_id)
    try:
        text, mode, model = ai.describe_video(db, video)
    except ai.AiError as exc:
        raise HTTPException(503, str(exc)) from exc
    video.ai_description = text
    video.ai_mode = mode
    db.commit()
    return DescribeOut(description=text, mode=mode, model=model)


@app.post("/api/videos/{video_id}/tags", response_model=VideoOut)
def add_tag(video_id: int, body: TagIn, db: Session = Depends(get_db)) -> VideoOut:
    video = _video_or_404(db, video_id)
    try:
        tag = get_or_create_tag(db, body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    exists = db.scalars(
        select(VideoTag).where(VideoTag.video_id == video.id, VideoTag.tag_id == tag.id)
    ).first()
    if exists is None:
        db.add(VideoTag(video_id=video.id, tag_id=tag.id))
    db.commit()
    db.refresh(video)
    return VideoOut(**serialize_video(db, video))


@app.delete("/api/videos/{video_id}/tags/{tag_id}", response_model=VideoOut)
def remove_tag(video_id: int, tag_id: int, db: Session = Depends(get_db)) -> VideoOut:
    video = _video_or_404(db, video_id)
    db.execute(delete(VideoTag).where(VideoTag.video_id == video.id, VideoTag.tag_id == tag_id))
    db.commit()
    db.refresh(video)
    return VideoOut(**serialize_video(db, video))


@app.get("/api/tags", response_model=list[TagOut])
def list_tags(db: Session = Depends(get_db)) -> list[TagOut]:
    rows = db.execute(
        select(Tag, func.count(VideoTag.video_id))
        .outerjoin(VideoTag, VideoTag.tag_id == Tag.id)
        .group_by(Tag.id)
        .order_by(func.lower(Tag.name))
    ).all()
    return [TagOut(id=tag.id, name=tag.name, count=int(count)) for tag, count in rows]


@app.get("/api/albums", response_model=list[AlbumOut])
def list_albums(db: Session = Depends(get_db)) -> list[AlbumOut]:
    albums = db.scalars(select(Album).order_by(func.lower(Album.name))).all()
    return [AlbumOut(**album_out(db, album)) for album in albums]


@app.post("/api/albums", response_model=AlbumOut)
def create_album(body: AlbumIn, db: Session = Depends(get_db)) -> AlbumOut:
    name = " ".join(body.name.split())
    existing = db.scalars(select(Album).where(func.lower(Album.name) == name.lower())).first()
    if existing:
        raise HTTPException(409, "An album with that name already exists.")
    album = Album(name=name, description=body.description.strip())
    db.add(album)
    db.commit()
    db.refresh(album)
    return AlbumOut(**album_out(db, album))


@app.patch("/api/albums/{album_id}", response_model=AlbumOut)
def patch_album(album_id: int, body: AlbumPatch, db: Session = Depends(get_db)) -> AlbumOut:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(404, "Album not found.")
    if body.name is not None:
        name = " ".join(body.name.split())
        clash = db.scalars(select(Album).where(func.lower(Album.name) == name.lower(), Album.id != album.id)).first()
        if clash:
            raise HTTPException(409, "An album with that name already exists.")
        album.name = name
    if body.description is not None:
        album.description = body.description.strip()
    db.commit()
    db.refresh(album)
    return AlbumOut(**album_out(db, album))


@app.delete("/api/albums/{album_id}")
def delete_album(album_id: int, db: Session = Depends(get_db)) -> dict:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(404, "Album not found.")
    db.delete(album)
    db.commit()
    return {"removed": True}


@app.post("/api/albums/{album_id}/videos", response_model=AlbumOut)
def add_to_album(album_id: int, body: AlbumVideoIn, db: Session = Depends(get_db)) -> AlbumOut:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(404, "Album not found.")
    _video_or_404(db, body.video_id)
    existing = db.scalars(
        select(AlbumItem).where(AlbumItem.album_id == album_id, AlbumItem.video_id == body.video_id)
    ).first()
    if existing is None:
        position = db.scalar(select(func.coalesce(func.max(AlbumItem.position), 0)).where(AlbumItem.album_id == album_id)) or 0
        db.add(AlbumItem(album_id=album_id, video_id=body.video_id, position=int(position) + 1))
        db.commit()
    return AlbumOut(**album_out(db, album))


@app.delete("/api/albums/{album_id}/videos/{video_id}", response_model=AlbumOut)
def remove_from_album(album_id: int, video_id: int, db: Session = Depends(get_db)) -> AlbumOut:
    album = db.get(Album, album_id)
    if album is None:
        raise HTTPException(404, "Album not found.")
    db.execute(delete(AlbumItem).where(AlbumItem.album_id == album_id, AlbumItem.video_id == video_id))
    db.commit()
    return AlbumOut(**album_out(db, album))


def _video_or_404(db: Session, video_id: int) -> Video:
    video = db.get(Video, video_id)
    if video is None:
        raise HTTPException(404, "Video not found.")
    return video


def _thumb_or_404(video: Video) -> Path:
    if not video.thumb_path:
        raise HTTPException(404, "No thumbnail yet.")
    path = Path(video.thumb_path)
    root = data_dir().resolve()
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise HTTPException(404, "Thumbnail file is missing.")
    return path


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
