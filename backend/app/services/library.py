"""Scan folders, persist metadata, and shape API records."""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.config import SKIP_DIRS, VIDEO_EXTENSIONS, data_dir
from app.models import Album, AlbumItem, Tag, Video, VideoTag, utcnow
from app.services import media
from app.services.settings_store import get_setting, set_setting

log = logging.getLogger("videoalbum.library")


def list_videos(root: Path) -> list[Path]:
    found: list[Path] = []
    if not root.is_dir():
        return found
    for dirpath, dirnames, filenames in os_walk(root):
        dirnames[:] = [name for name in dirnames if name.lower() not in SKIP_DIRS and not name.startswith(".")]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.suffix.lower() in VIDEO_EXTENSIONS:
                found.append(path)
    found.sort(key=lambda item: str(item).lower())
    return found


def os_walk(root: Path):
    import os

    return os.walk(root)


def ingest_file(db: Session, path: Path) -> str:
    """Return 'added', 'skipped', or 'failed'."""
    resolved = str(path.resolve())
    existing = db.scalars(select(Video).where(Video.path == resolved)).first()
    if existing:
        return "skipped"
    video = Video(
        path=resolved,
        filename=path.name,
        title=path.stem,
        description="",
        imported_at=utcnow(),
    )
    try:
        meta = media.probe(path)
        video.duration = meta["duration"]
        video.width = meta["width"]
        video.height = meta["height"]
        video.video_codec = meta["video_codec"]
        video.audio_codec = meta["audio_codec"]
        video.size_bytes = meta["size_bytes"] or path.stat().st_size
        video.bitrate = meta["bitrate"]
        video.taken_at = meta["taken_at"]
        video.size_bytes = video.size_bytes or path.stat().st_size
    except Exception as exc:  # noqa: BLE001 — keep the file in the library and surface the probe error
        log.warning("probe failed for %s: %s", path, exc)
        video.probe_error = str(exc)[:500]
        video.size_bytes = path.stat().st_size if path.is_file() else 0
    db.add(video)
    db.flush()
    thumb = data_dir() / "thumbnails" / f"{video.id}.jpg"
    use_qsv = get_setting(db, "qsv_available") == "1" and get_setting(db, "qsv_thumbs") == "1"
    try:
        analysis = media.extract_thumbnail(path, thumb, video.duration or 0, use_qsv)
        video.thumb_path = str(thumb)
        video.brightness = analysis["brightness"]
        video.accent_color = analysis["accent_color"]
        if analysis.get("qsv_failed"):
            set_setting(db, "qsv_thumbs", "0")
    except Exception as exc:  # noqa: BLE001
        log.warning("thumbnail failed for %s: %s", path, exc)
        if video.probe_error:
            video.probe_error = (video.probe_error + " " + str(exc))[:500]
        else:
            video.probe_error = str(exc)[:500]
    return "added"


def video_query(db: Session, *, q: str, album_id: int | None, tag_id: int | None, favorite: bool | None, sort: str):
    stmt = select(Video)
    if q.strip():
        like = f"%{q.strip().lower()}%"
        tag_ids = select(VideoTag.video_id).join(Tag, Tag.id == VideoTag.tag_id).where(func.lower(Tag.name).like(like))
        stmt = stmt.where(
            or_(
                func.lower(Video.title).like(like),
                func.lower(Video.filename).like(like),
                func.lower(Video.description).like(like),
                func.lower(Video.ai_description).like(like),
                Video.id.in_(tag_ids),
            )
        )
    if favorite is True:
        stmt = stmt.where(Video.favorite.is_(True))
    if album_id is not None:
        stmt = stmt.join(AlbumItem, AlbumItem.video_id == Video.id).where(AlbumItem.album_id == album_id)
    if tag_id is not None:
        stmt = stmt.join(VideoTag, VideoTag.video_id == Video.id).where(VideoTag.tag_id == tag_id)
    sort_map = {
        "imported": Video.imported_at,
        "title": Video.title,
        "duration": Video.duration,
        "size": Video.size_bytes,
        "taken": Video.taken_at,
    }
    column = sort_map.get(sort, Video.imported_at)
    if sort == "title":
        stmt = stmt.order_by(column.asc(), Video.id.asc())
    else:
        stmt = stmt.order_by(column.desc(), Video.id.desc())
    return stmt


def serialize_video(db: Session, video: Video) -> dict:
    tags = list(
        db.scalars(
            select(Tag)
            .join(VideoTag, VideoTag.tag_id == Tag.id)
            .where(VideoTag.video_id == video.id)
            .order_by(func.lower(Tag.name))
        ).all()
    )
    album_ids = list(
        db.scalars(select(AlbumItem.album_id).where(AlbumItem.video_id == video.id)).all()
    )
    missing = not Path(video.path).is_file()
    return {
        "id": video.id,
        "path": video.path,
        "filename": video.filename,
        "title": video.title,
        "description": video.description or "",
        "duration": video.duration or 0,
        "width": video.width or 0,
        "height": video.height or 0,
        "video_codec": video.video_codec or "",
        "audio_codec": video.audio_codec or "",
        "size_bytes": video.size_bytes or 0,
        "bitrate": video.bitrate or 0,
        "taken_at": video.taken_at,
        "imported_at": video.imported_at,
        "brightness": video.brightness or 0,
        "accent_color": video.accent_color or "",
        "favorite": bool(video.favorite),
        "ai_description": video.ai_description or "",
        "ai_mode": video.ai_mode or "",
        "probe_error": video.probe_error or "",
        "missing": missing,
        "tags": [{"id": tag.id, "name": tag.name, "count": 0} for tag in tags],
        "album_ids": album_ids,
        "thumbnail_url": f"/api/videos/{video.id}/thumbnail" if video.thumb_path else None,
    }


def get_or_create_tag(db: Session, name: str) -> Tag:
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        raise ValueError("Tag name is empty")
    existing = db.scalars(select(Tag).where(func.lower(Tag.name) == cleaned.lower())).first()
    if existing:
        return existing
    tag = Tag(name=cleaned)
    db.add(tag)
    db.flush()
    return tag


def remove_video(db: Session, video: Video) -> None:
    thumb = Path(video.thumb_path) if video.thumb_path else None
    db.execute(delete(VideoTag).where(VideoTag.video_id == video.id))
    db.execute(delete(AlbumItem).where(AlbumItem.video_id == video.id))
    db.delete(video)
    db.flush()
    if thumb and thumb.is_file():
        data_root = data_dir().resolve()
        if thumb.resolve().is_relative_to(data_root):
            thumb.unlink(missing_ok=True)


def album_out(db: Session, album: Album) -> dict:
    ids = list(db.scalars(select(AlbumItem.video_id).where(AlbumItem.album_id == album.id).order_by(AlbumItem.position, AlbumItem.video_id)).all())
    return {
        "id": album.id,
        "name": album.name,
        "description": album.description or "",
        "video_count": len(ids),
        "cover_video_id": ids[0] if ids else None,
    }
