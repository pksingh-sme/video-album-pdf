"""Sample a video, drop near-duplicate frames, and pick a diverse set.

Scores describe visual clarity and scene novelty. They do not mean that an
event happened in the frame.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.services.media import MediaError, ffmpeg_bin

MAX_FRAMES = 100
FRAME_INTERVAL = 2.0
PROFILES = {
    "quick": {"scene_threshold": 0.45},
    "balanced": {"scene_threshold": 0.34},
    "detailed": {"scene_threshold": 0.28},
}
HAMMING_DUP = 10


class AnalysisCancelled(RuntimeError):
    pass


@dataclass
class FrameRecord:
    timestamp: float
    image_path: str
    width: int
    height: int
    phash: int
    sharpness: float
    brightness: float
    scene_index: int
    scene_change: bool
    group_size: int = 1
    score: float = 0
    reasons: list[str] = field(default_factory=list)
    selected: bool = False
    position: int = 0


def plan_sample_times(duration: float, profile: str) -> list[float]:
    """One frame every two seconds, never more than 100, from the start of the video."""
    del profile
    if duration <= 0.2:
        return [0.0]
    samples = min(MAX_FRAMES, max(1, int(duration / FRAME_INTERVAL)))
    times = []
    for index in range(samples):
        stamp = round(index * FRAME_INTERVAL, 3)
        if stamp >= duration - 0.05:
            break
        times.append(stamp)
    return (times or [0.0])[:MAX_FRAMES]


def contain(box_w: float, box_h: float, img_w: float, img_h: float) -> tuple[float, float]:
    """Largest size that fits in the box without cropping or stretching."""
    if img_w <= 0 or img_h <= 0:
        return 0.0, 0.0
    scale = min(box_w / img_w, box_h / img_h)
    return img_w * scale, img_h * scale


def analyze_file(
    src: Path,
    dest_dir: Path,
    profile: str,
    highlight_count: int,
    should_stop,
) -> tuple[list[FrameRecord], int, int, str]:
    duration = _duration_hint(src)
    times = plan_sample_times(duration, profile)
    if should_stop():
        raise AnalysisCancelled()
    paths = _extract(src, dest_dir, times, should_stop)
    records = _measure(paths, times, PROFILES.get(profile, PROFILES["balanced"])["scene_threshold"])
    raw_count = len(records)
    kept, removed = _collapse_duplicates(records)
    _mark_reasons(kept)
    _mark_selected(kept, highlight_count, duration or (times[-1] if times else 1))
    note = (
        f"Sampled {raw_count} frames, one every {FRAME_INTERVAL:.0f} seconds, at most {MAX_FRAMES}. "
        f"Removed {removed} near-duplicate frames. "
        "The ranking prefers scene changes, clearer frames, and visual variety. "
        "It does not decide that an event happened."
    )
    return kept, raw_count, removed, note


def _duration_hint(src: Path) -> float:
    from app.services.media import probe

    try:
        return float(probe(src).get("duration") or 0)
    except MediaError:
        return 0.0


def _extract(src: Path, dest_dir: Path, times: list[float], should_stop) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for old in dest_dir.glob("frame_*.jpg"):
        old.unlink()
    times = times[:MAX_FRAMES]
    interval = times[1] - times[0] if len(times) > 1 else FRAME_INTERVAL
    interval = max(interval, FRAME_INTERVAL)
    fps = 1.0 / interval
    pattern = dest_dir / "frame_%04d.jpg"
    cmd = [
        ffmpeg_bin(),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vf",
        f"fps={fps:.4f},scale='min(1600,iw)':-2",
        "-frames:v",
        str(min(len(times), MAX_FRAMES)),
        "-q:v",
        "3",
        str(pattern),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    err_parts: list[str] = []

    def _drain() -> None:
        if proc.stderr is not None:
            err_parts.append(proc.stderr.read())

    drainer = threading.Thread(target=_drain, name="ffmpeg-log", daemon=True)
    drainer.start()
    while proc.poll() is None:
        if should_stop():
            proc.kill()
            proc.wait(timeout=5)
            drainer.join(timeout=2)
            raise AnalysisCancelled()
        time.sleep(0.25)
    drainer.join(timeout=5)
    if proc.returncode != 0:
        detail = "".join(err_parts).strip() or "ffmpeg frame extract failed"
        raise MediaError(detail[-400:])
    files = sorted(dest_dir.glob("frame_*.jpg"))
    if not files:
        raise MediaError("No frames could be read from this video.")
    return files


def _measure(paths: list[Path], times: list[float], scene_threshold: float) -> list[FrameRecord]:
    records: list[FrameRecord] = []
    previous = None
    scene_index = 0
    for index, path in enumerate(paths):
        raw = np.fromfile(path, dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if image is None:
            continue
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        scene_change = False
        if previous is not None:
            diff = cv2.compareHist(previous, hist, cv2.HISTCMP_BHATTACHARYYA)
            if diff >= scene_threshold:
                scene_index += 1
                scene_change = True
        previous = hist
        height, width = image.shape[:2]
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        exposure = 1.0 if 35 <= brightness <= 220 else 0.45
        sharp_n = min(sharpness / 180.0, 1.0)
        score = 0.45 * sharp_n + 0.2 * exposure + (0.35 if scene_change else 0.1)
        stamp = times[index] if index < len(times) else times[-1]
        records.append(
            FrameRecord(
                timestamp=float(stamp),
                image_path=str(path),
                width=int(width),
                height=int(height),
                phash=_dhash(gray),
                sharpness=round(sharpness, 2),
                brightness=round(brightness, 2),
                scene_index=scene_index,
                scene_change=scene_change,
                score=round(score, 4),
            )
        )
    return records


def _dhash(gray: np.ndarray) -> int:
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for index, value in enumerate(diff.flatten()):
        if bool(value):
            bits |= 1 << int(index)
    return bits


def _hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _collapse_duplicates(records: list[FrameRecord]) -> tuple[list[FrameRecord], int]:
    clusters: list[list[FrameRecord]] = []
    for record in records:
        placed = False
        for cluster in clusters:
            if _hamming(record.phash, cluster[0].phash) <= HAMMING_DUP:
                cluster.append(record)
                placed = True
                break
        if not placed:
            clusters.append([record])
    kept: list[FrameRecord] = []
    for cluster in clusters:
        best = max(cluster, key=lambda item: (item.score, item.sharpness))
        best.group_size = len(cluster)
        best.scene_change = any(item.scene_change for item in cluster)
        if best.scene_change:
            best.score = round(min(1.0, best.score + 0.05), 4)
        kept.append(best)
        for extra in cluster:
            if extra is not best:
                Path(extra.image_path).unlink(missing_ok=True)
    kept.sort(key=lambda item: item.timestamp)
    removed = len(records) - len(kept)
    return kept, removed


def _mark_reasons(records: list[FrameRecord]) -> None:
    if not records:
        return
    median_sharp = sorted(item.sharpness for item in records)[len(records) // 2]
    for record in records:
        reasons = ["representative"]
        if record.scene_change:
            reasons.append("scene_change")
        if record.sharpness >= median_sharp and record.sharpness > 20:
            reasons.append("clearer_frame")
        if 35 <= record.brightness <= 220:
            reasons.append("balanced_exposure")
        record.reasons = reasons


def _mark_selected(records: list[FrameRecord], highlight_count: int, duration: float) -> None:
    count = max(1, highlight_count)
    chosen = _diversify(records, count, duration)
    chosen_ids = {id(item) for item in chosen}
    ordered = sorted(records, key=lambda item: item.timestamp)
    selected_position = 0
    spare_position = len(chosen)
    for record in ordered:
        record.selected = id(record) in chosen_ids
        if record.selected:
            record.position = selected_position
            selected_position += 1
        else:
            record.position = spare_position
            spare_position += 1


def _diversify(records: list[FrameRecord], count: int, duration: float) -> list[FrameRecord]:
    if len(records) <= count:
        return list(records)
    span = duration or 1.0
    remaining = list(records)
    first = max(remaining, key=lambda item: (item.scene_change, item.score))
    selected = [first]
    remaining.remove(first)
    while remaining and len(selected) < count:
        def variety(candidate: FrameRecord) -> float:
            nearest = min(
                abs(candidate.timestamp - item.timestamp) / span + _hamming(candidate.phash, item.phash) / 64
                for item in selected
            )
            scenes = {item.scene_index for item in selected}
            bonus = 0.25 if candidate.scene_change and candidate.scene_index not in scenes else 0.0
            return nearest + bonus + candidate.score * 0.05

        pick = max(remaining, key=variety)
        selected.append(pick)
        remaining.remove(pick)
    return selected


def apply_highlight_count(records: list[FrameRecord], highlight_count: int, duration: float) -> None:
    _mark_selected(records, highlight_count, duration)
