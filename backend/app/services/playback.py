"""Serve a movie the browser can play.

MP4 with H.264 and AAC is sent unchanged. MOV and other common files that use
HEVC, PCM audio, or a container the browser cannot read are converted to H.264
and AAC on first play. Later plays reuse that copy. The original file is never
modified.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

from app.config import data_dir, skip_qsv
from app.models import Video
from app.services.media import ffmpeg_bin, test_qsv

_NATIVE_EXT = {".mp4", ".m4v", ".mov"}
_NATIVE_VIDEO = {"h264", "avc", "avc1"}
_NATIVE_AUDIO = {"", "aac", "mp3", "mp4a"}
_WEBM_VIDEO = {"vp8", "vp9", "av1"}
_WEBM_AUDIO = {"", "opus", "vorbis"}

_jobs: dict[str, "PlaybackJob"] = {}
_guard = threading.Lock()
_qsv: bool | None = None


class PlaybackJob:
    def __init__(self, path: Path, marker: Path) -> None:
        self.path = path
        self.marker = marker
        self.done = threading.Event()
        self.error = ""


def browser_native(video: Video) -> bool:
    ext = Path(video.filename or video.path).suffix.lower()
    picture = (video.video_codec or "").lower()
    audio = (video.audio_codec or "").lower()
    if ext == ".webm" and picture in _WEBM_VIDEO and audio in _WEBM_AUDIO:
        return True
    return ext in _NATIVE_EXT and picture in _NATIVE_VIDEO and audio in _NATIVE_AUDIO


def media_type_for(path: Path) -> str:
    if path.suffix.lower() == ".webm":
        return "video/webm"
    return "video/mp4"


def stream_response(video: Video, source: Path) -> FileResponse:
    if browser_native(video):
        return FileResponse(source, media_type=media_type_for(source), filename=video.filename, content_disposition_type="inline")
    ready = _finished_copy(video, source)
    if ready is None:
        job = _start(video, source)
        timeout = max(90, int((video.duration or 0) * 8) + 40)
        if not job.done.wait(timeout):
            raise HTTPException(422, "Preparing this movie took too long.")
        if job.error or not job.path.is_file():
            raise HTTPException(422, job.error or "This movie could not be prepared for playback.")
        ready = job.path
    return FileResponse(ready, media_type="video/mp4", filename=f"{source.stem}.mp4", content_disposition_type="inline")


def _finished_copy(video: Video, source: Path) -> Path | None:
    target, marker = _paths(video, source)
    if marker.is_file() and target.is_file() and target.stat().st_size > 32:
        return target
    return None


def _paths(video: Video, source: Path) -> tuple[Path, Path]:
    stat = source.stat()
    folder = data_dir() / "playback"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{video.id}-{stat.st_size}-{stat.st_mtime_ns}"
    return folder / f"{stem}.mp4", folder / f"{stem}.done"


def _start(video: Video, source: Path) -> PlaybackJob:
    target, marker = _paths(video, source)
    with _guard:
        current = _jobs.get(target.name)
        if current is not None and not (current.done.is_set() and current.error):
            return current
        job = PlaybackJob(target, marker)
        _jobs[target.name] = job
        threading.Thread(target=_convert, args=(job, video, source), name=f"play-{video.id}", daemon=True).start()
        return job


def _convert(job: PlaybackJob, video: Video, source: Path) -> None:
    try:
        use_qsv = _qsv_available()
        ok, detail = _encode(source, job.path, use_qsv, video.audio_codec or "", video.duration or 0)
        if not ok and use_qsv:
            job.path.unlink(missing_ok=True)
            ok, detail = _encode(source, job.path, False, video.audio_codec or "", video.duration or 0)
        if not ok or not job.path.is_file() or job.path.stat().st_size < 32:
            job.error = detail or "This movie could not be prepared for playback."
            job.path.unlink(missing_ok=True)
            return
        job.marker.write_text("ok", encoding="ascii")
        _drop_older_copies(video.id, job.path)
    except Exception as exc:  # noqa: BLE001
        job.error = str(exc)[:300]
        job.path.unlink(missing_ok=True)
    finally:
        job.done.set()


def _encode(source: Path, dest: Path, use_qsv: bool, audio_codec: str, duration: float) -> tuple[bool, str]:
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]
    if use_qsv:
        cmd += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=nv12", "-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "23"]
    else:
        cmd += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
    if audio_codec.strip():
        cmd += ["-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", "-f", "mp4", str(dest)]
    timeout = max(90, int(duration * 8) + 30)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        dest.unlink(missing_ok=True)
        return False, "Preparing this movie took too long."
    except OSError as exc:
        return False, str(exc)[:300]
    if proc.returncode != 0:
        dest.unlink(missing_ok=True)
        detail = (proc.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
        return False, " ".join(detail[-2:])[:300] or "ffmpeg could not convert this movie."
    return True, ""


def _qsv_available() -> bool:
    global _qsv
    if _qsv is not None:
        return _qsv
    if skip_qsv():
        _qsv = False
        return False
    _qsv = test_qsv(force=False)[0]
    return _qsv


def _drop_older_copies(video_id: int, keep: Path) -> None:
    prefix = f"{video_id}-"
    for path in keep.parent.glob(f"{prefix}*"):
        if path.name in {keep.name, f"{keep.stem}.done"}:
            continue
        path.unlink(missing_ok=True)
