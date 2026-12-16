"""FFmpeg metadata, thumbnails, frame analysis, and Quick Sync detection."""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.config import skip_qsv, tool_path

log = logging.getLogger("videoalbum.media")


class MediaError(RuntimeError):
    pass


def ffmpeg_bin() -> str:
    path = tool_path("ffmpeg")
    if not path:
        raise MediaError("ffmpeg was not found")
    return path


def ffprobe_bin() -> str:
    path = tool_path("ffprobe")
    if not path:
        raise MediaError("ffprobe was not found")
    return path


def ffmpeg_version() -> str:
    try:
        proc = subprocess.run(
            [ffmpeg_bin(), "-version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (MediaError, subprocess.TimeoutExpired, OSError) as exc:
        return str(exc)
    line = (proc.stdout or proc.stderr or "").splitlines()
    return line[0].strip() if line else ""


def _run(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def probe(path: Path) -> dict:
    proc = _run(
        [
            ffprobe_bin(),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        timeout=40,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "ffprobe failed").strip()
        raise MediaError(detail[-500:])
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("ffprobe returned invalid JSON") from exc

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    rotation = _rotation(video)
    if rotation in {90, 270}:
        width, height = height, width
    duration = _float(fmt.get("duration")) or _float(video.get("duration"))
    size_bytes = int(_float(fmt.get("size")) or path.stat().st_size)
    bitrate = int(_float(fmt.get("bit_rate")) or 0)
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "video_codec": str(video.get("codec_name") or ""),
        "audio_codec": str(audio.get("codec_name") or ""),
        "size_bytes": size_bytes,
        "bitrate": bitrate,
        "taken_at": _taken_at(fmt, video),
    }


def _rotation(stream: dict) -> int:
    tags = stream.get("tags") or {}
    raw = tags.get("rotate")
    if raw is not None:
        try:
            return int(raw) % 360
        except (TypeError, ValueError):
            pass
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(side["rotation"]) % 360
            except (TypeError, ValueError):
                continue
    return 0


def _float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _taken_at(fmt: dict, video: dict) -> datetime | None:
    tags = {}
    tags.update(fmt.get("tags") or {})
    tags.update(video.get("tags") or {})
    for key in ("creation_time", "com.apple.quicktime.creationdate", "date"):
        raw = tags.get(key)
        if not raw:
            continue
        text = str(raw).strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            continue
    return None


def test_qsv(force: bool = False) -> tuple[bool, str]:
    if skip_qsv() and not force:
        return False, "Quick Sync test skipped by VIDEOALBUM_SKIP_QSV"
    from app.config import data_dir

    dest = data_dir() / "qsv-probe.mp4"
    try:
        proc = _run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.4:size=160x120:rate=15",
                "-c:v",
                "h264_qsv",
                "-frames:v",
                "6",
                str(dest),
            ],
            timeout=25,
        )
    except subprocess.TimeoutExpired:
        return False, "Quick Sync encode timed out"
    except (MediaError, OSError) as exc:
        return False, str(exc)
    finally:
        dest.unlink(missing_ok=True)
    if proc.returncode == 0:
        return True, "h264_qsv encode succeeded"
    detail = (proc.stderr or "h264_qsv failed").strip().splitlines()
    tail = " ".join(detail[-3:])[:400]
    return False, tail or "h264_qsv failed"


def extract_thumbnail(src: Path, dest: Path, duration: float, use_qsv: bool) -> dict:
    """Grab a representative frame, skip near-black frames, then analyze it."""
    stamps = _seek_points(duration)
    last_error = "thumbnail failed"
    qsv_failed = False
    for index, stamp in enumerate(stamps):
        allow_qsv = use_qsv and not qsv_failed
        ok, error, used_qsv = _grab_frame(src, dest, stamp, allow_qsv)
        if not ok and allow_qsv:
            qsv_failed = True
            ok, error, used_qsv = _grab_frame(src, dest, stamp, False)
        if not ok:
            last_error = error
            continue
        analysis = analyze_image(dest)
        if analysis["brightness"] < 12 and index < len(stamps) - 1:
            last_error = "frame was nearly black"
            continue
        analysis["qsv_failed"] = qsv_failed
        analysis["used_qsv"] = used_qsv
        return analysis
    raise MediaError(last_error)


def _seek_points(duration: float) -> list[float]:
    if duration <= 0.2:
        return [0.0]
    points = [min(1.0, duration * 0.1), duration * 0.3, duration * 0.55, 0.0]
    unique: list[float] = []
    for point in points:
        clamped = max(0.0, min(point, max(duration - 0.05, 0.0)))
        if not any(abs(clamped - existing) < 0.05 for existing in unique):
            unique.append(clamped)
    return unique


def _grab_frame(src: Path, dest: Path, stamp: float, use_qsv: bool) -> tuple[bool, str, bool]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg_bin(), "-hide_banner", "-y"]
    if use_qsv:
        cmd += ["-hwaccel", "qsv"]
    cmd += ["-ss", f"{stamp:.3f}", "-i", str(src), "-frames:v", "1", "-q:v", "3", str(dest)]
    try:
        proc = _run(cmd, timeout=45)
    except subprocess.TimeoutExpired:
        return False, "ffmpeg thumbnail timed out", use_qsv
    except (MediaError, OSError) as exc:
        return False, str(exc), use_qsv
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size < 32:
        detail = (proc.stderr or "ffmpeg thumbnail failed").strip().splitlines()
        return False, " ".join(detail[-2:])[:400], use_qsv
    return True, "", use_qsv


def analyze_image(path: Path) -> dict:
    """OpenCV reads the frame (Unicode-safe). Pillow writes a normalized JPEG."""
    raw = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise MediaError("OpenCV could not read the thumbnail")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    brightness = float(gray.mean())
    height, width = image.shape[:2]
    y0, y1 = height // 4, max(height // 4 + 1, (height * 3) // 4)
    x0, x1 = width // 4, max(width // 4 + 1, (width * 3) // 4)
    crop = image[y0:y1, x0:x1]
    mean = crop.reshape(-1, 3).mean(axis=0)
    accent = "#{:02x}{:02x}{:02x}".format(int(mean[2]), int(mean[1]), int(mean[0]))
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    pillow = Image.fromarray(rgb)
    pillow.thumbnail((960, 960))
    pillow.save(path, "JPEG", quality=82, optimize=True)
    return {"brightness": round(brightness, 2), "accent_color": accent}


def frame_jpeg(src: Path, stamp: float) -> bytes | None:
    """One JPEG frame in memory, for an optional local vision model."""
    cmd = [
        ffmpeg_bin(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{stamp:.3f}",
        "-i",
        str(src),
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-q:v",
        "5",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
    except (MediaError, subprocess.TimeoutExpired, OSError) as exc:
        log.info("frame extract failed: %s", exc)
        return None
    if proc.returncode != 0 or len(proc.stdout) < 32:
        return None
    return proc.stdout
