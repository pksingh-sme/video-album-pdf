"""Library tables. Source videos stay where the user imported them."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(String, unique=True, index=True)
    filename: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    duration: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    video_codec: Mapped[str] = mapped_column(String, default="")
    audio_codec: Mapped[str] = mapped_column(String, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    bitrate: Mapped[int] = mapped_column(Integer, default=0)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    thumb_path: Mapped[str] = mapped_column(String, default="")
    brightness: Mapped[float] = mapped_column(Float, default=0)
    accent_color: Mapped[str] = mapped_column(String, default="")
    favorite: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    ai_description: Mapped[str] = mapped_column(Text, default="")
    ai_mode: Mapped[str] = mapped_column(String, default="")
    probe_error: Mapped[str] = mapped_column(Text, default="")


class Album(Base):
    __tablename__ = "albums"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list[AlbumItem]] = relationship(back_populates="album", cascade="all, delete-orphan")


class AlbumItem(Base):
    __tablename__ = "album_items"

    album_id: Mapped[int] = mapped_column(ForeignKey("albums.id", ondelete="CASCADE"), primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    album: Mapped[Album] = relationship(back_populates="items")
    video: Mapped[Video] = relationship()


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, index=True)


class VideoTag(Base):
    __tablename__ = "video_tags"
    __table_args__ = (UniqueConstraint("video_id", "tag_id"),)

    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, default="import")
    status: Mapped[str] = mapped_column(String, default="queued", index=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Storybook(Base):
    """A reusable PDF story project. It references a library video and never copies it."""

    __tablename__ = "storybooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    subtitle: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    closing: Mapped[str] = mapped_column(Text, default="")
    writing_style: Mapped[str] = mapped_column(String, default="essay")
    writing_length: Mapped[str] = mapped_column(String, default="detailed")
    title_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    subtitle_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    intro_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    closing_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    details_state: Mapped[str] = mapped_column(String, default="")
    details_note: Mapped[str] = mapped_column(Text, default="")
    template: Mapped[str] = mapped_column(String, default="cinematic")
    page_size: Mapped[str] = mapped_column(String, default="a4-portrait")
    quality: Mapped[str] = mapped_column(String, default="print")
    highlight_count: Mapped[int] = mapped_column(Integer, default=10)
    profile: Mapped[str] = mapped_column(String, default="balanced")
    status: Mapped[str] = mapped_column(String, default="draft", index=True)
    fingerprint: Mapped[str] = mapped_column(String, default="")
    duplicates_removed: Mapped[int] = mapped_column(Integer, default=0)
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    analysis_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    moments: Mapped[list[Moment]] = relationship(back_populates="storybook", cascade="all, delete-orphan")
    exports: Mapped[list[StoryExport]] = relationship(back_populates="storybook", cascade="all, delete-orphan")


class Moment(Base):
    __tablename__ = "moments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    storybook_id: Mapped[int] = mapped_column(ForeignKey("storybooks.id", ondelete="CASCADE"), index=True)
    timestamp: Mapped[float] = mapped_column(Float, default=0)
    scene_index: Mapped[int] = mapped_column(Integer, default=0)
    image_path: Mapped[str] = mapped_column(String, default="")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    phash: Mapped[str] = mapped_column(String, default="")
    sharpness: Mapped[float] = mapped_column(Float, default=0)
    brightness: Mapped[float] = mapped_column(Float, default=0)
    scene_change: Mapped[bool] = mapped_column(Boolean, default=False)
    reasons: Mapped[str] = mapped_column(Text, default="[]")
    group_size: Mapped[int] = mapped_column(Integer, default=1)
    score: Mapped[float] = mapped_column(Float, default=0)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    caption: Mapped[str] = mapped_column(Text, default="")
    caption_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    essay_title: Mapped[str] = mapped_column(Text, default="")
    essay_body: Mapped[str] = mapped_column(Text, default="")
    title_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    story_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    comparison_note: Mapped[str] = mapped_column(Text, default="")
    is_cover: Mapped[bool] = mapped_column(Boolean, default=False)

    storybook: Mapped[Storybook] = relationship(back_populates="moments")


class StoryExport(Base):
    __tablename__ = "story_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    storybook_id: Mapped[int] = mapped_column(ForeignKey("storybooks.id", ondelete="CASCADE"), index=True)
    template: Mapped[str] = mapped_column(String)
    page_size: Mapped[str] = mapped_column(String)
    quality: Mapped[str] = mapped_column(String)
    path: Mapped[str] = mapped_column(String)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    storybook: Mapped[Storybook] = relationship(back_populates="exports")


class MomentReading(Base):
    """Structured reading of one frame. Classical measurements never pretend to be a vision description."""

    __tablename__ = "moment_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    moment_id: Mapped[int] = mapped_column(ForeignKey("moments.id", ondelete="CASCADE"), unique=True, index=True)
    source: Mapped[str] = mapped_column(String, default="classical")
    model: Mapped[str] = mapped_column(String, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[str] = mapped_column(String, default="measured")
    payload: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StoryNarrative(Base):
    __tablename__ = "story_narratives"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    storybook_id: Mapped[int] = mapped_column(ForeignKey("storybooks.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String, default="classical")
    model: Mapped[str] = mapped_column(String, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    chapters: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
