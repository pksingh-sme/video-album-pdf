"""API contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TagOut(BaseModel):
    id: int
    name: str
    count: int = 0


class VideoOut(BaseModel):
    id: int
    path: str
    filename: str
    title: str
    description: str
    duration: float
    width: int
    height: int
    video_codec: str
    audio_codec: str
    size_bytes: int
    bitrate: int
    taken_at: datetime | None
    imported_at: datetime
    brightness: float
    accent_color: str
    favorite: bool
    ai_description: str
    ai_mode: str
    probe_error: str
    missing: bool
    tags: list[TagOut]
    album_ids: list[int]
    thumbnail_url: str | None


class VideoList(BaseModel):
    items: list[VideoOut]
    total: int


class VideoPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    favorite: bool | None = None


class ImportRequest(BaseModel):
    path: str = Field(min_length=1)


class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    total: int
    done: int
    skipped: int
    failed: int
    message: str


class AlbumIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class AlbumPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class AlbumOut(BaseModel):
    id: int
    name: str
    description: str
    video_count: int
    cover_video_id: int | None


class AlbumVideoIn(BaseModel):
    video_id: int


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class SettingsOut(BaseModel):
    data_dir: str
    ollama_url: str
    ollama_model: str
    vision_model: str
    writer_model: str = ""


class SettingsPatch(BaseModel):
    ollama_url: str | None = None
    ollama_model: str | None = None
    vision_model: str | None = None
    writer_model: str | None = None


class QsvStatus(BaseModel):
    available: bool
    tested: bool
    detail: str


class OllamaStatus(BaseModel):
    reachable: bool
    models: list[str]
    configured_model: str
    detail: str
    vision_models: list[str] = []
    active_vision_model: str = ""
    vision_detail: str = ""


class SystemOut(BaseModel):
    data_dir: str
    ffmpeg_path: str | None
    ffprobe_path: str | None
    ffmpeg_version: str
    qsv: QsvStatus
    ollama: OllamaStatus


class DescribeOut(BaseModel):
    description: str
    mode: str
    model: str
