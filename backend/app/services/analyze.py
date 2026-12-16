"""Discover candidate frames across a whole video, then pick highlights.

Discovery and highlight selection are separate. The highlight count chooses
among saved candidates. It does not decide how much of the video is examined.
Scores describe clarity, exposure, and scene novelty. They do not mean that an
event happened in the frame.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.services.media import MediaError, ffmpeg_bin

SAMPLER_ID = "cover2"
FRAME_INTERVAL = 2.0
MAX_CANDIDATES = 72
HAMMING_DUP = 10
PROFILES = {
    "quick": {"scene_threshold": 0.45, "budget": 28},
    "balanced": {"scene_threshold": 0.34, "budget": 40},
    "detailed": {"scene_threshold": 0.28, "budget": 56},
}
_PTS_TIME = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")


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
    scene_delta: float = 0
    color: tuple[int, int, int] = (0, 0, 0)
    reasons: list[str] = field(default_factory=list)
    selected: bool = False
    position: int = 0


def plan_sample_times(duration: float, profile: str) -> list[float]:
    """Coverage grid from the start of the video through the end.

    Short videos stay near one frame every two seconds. Longer videos stretch
    that spacing so the same budget still reaches the end.
    """
    spec = PROFILES.get(profile, PROFILES["balanced"])
    if duration <= 0.2:
        return [0.0]
    interval = max(FRAME_INTERVAL, duration / spec["budget"])
    times: list[float] = []
    stamp = 0.0
    while stamp < duration - 0.08 and len(times) < spec["budget"]:
        times.append(round(stamp, 3))
        stamp += interval
    end = round(max(0.0, duration - min(0.35, duration * 0.04)), 3)
    if not times:
        return [0.0]
    if end - times[-1] >= interval * 0.45:
        times.append(end)
    else:
        times[-1] = end
    return times


def candidate_times(duration: float, profile: str, scene_times: list[float]) -> list[float]:
    """Merge the coverage grid with scene changes, spread across the duration."""
    grid = plan_sample_times(duration, profile)
    tagged = [(stamp, False) for stamp in grid]
    for stamp in scene_times:
        if 0 <= stamp < max(duration, 0.01):
            tagged.append((round(stamp, 3), True))
    tagged.sort()
    merged: list[tuple[float, bool]] = []
    for stamp, scene in tagged:
        if merged and stamp - merged[-1][0] < 0.7:
            previous, previous_scene = merged[-1]
            merged[-1] = (previous, previous_scene or scene)
            continue
        merged.append((stamp, scene))
    if not merged:
        return [0.0]
    if len(merged) <= MAX_CANDIDATES:
        return [stamp for stamp, _scene in merged]
    span = max(duration, merged[-1][0], 0.001)
    chosen: list[float] = []
    for index in range(MAX_CANDIDATES):
        start = span * index / MAX_CANDIDATES
        end = span * (index + 1) / MAX_CANDIDATES
        group = [(stamp, scene) for stamp, scene in merged if start <= stamp < end or (index == MAX_CANDIDATES - 1 and stamp >= start)]
        if not group:
            continue
        scenes = [stamp for stamp, scene in group if scene]
        chosen.append(scenes[len(scenes) // 2] if scenes else group[len(group) // 2][0])
    if chosen[-1] < merged[-1][0] - 0.5:
        chosen.append(merged[-1][0])
    return chosen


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
    if should_stop():
        raise AnalysisCancelled()
    scout_started = time.perf_counter()
    scenes = _scene_times(src, profile, should_stop)
    scout_seconds = time.perf_counter() - scout_started
    times = candidate_times(duration, profile, scenes)
    incoming = dest_dir / "_incoming"
    if incoming.exists():
        shutil.rmtree(incoming, ignore_errors=True)
    try:
        extract_started = time.perf_counter()
        paths = _extract(src, incoming, times, should_stop)
        extract_seconds = time.perf_counter() - extract_started
        threshold = PROFILES.get(profile, PROFILES["balanced"])["scene_threshold"]
        records = _measure(paths, _align_times(times, len(paths)), threshold)
        raw_count = len(records)
        kept, removed = _collapse_duplicates(records)
        _mark_reasons(kept)
        _mark_selected(kept, highlight_count, duration or (kept[-1].timestamp if kept else 1))
        _publish(incoming, dest_dir, kept)
        _write_candidates(dest_dir, profile, duration, kept)
    except Exception:
        shutil.rmtree(incoming, ignore_errors=True)
        raise
    shown = duration if duration > 0 else (kept[-1].timestamp if kept else 0)
    note = (
        f"Covered the full {shown:.0f}s. "
        f"{raw_count} candidates, {removed} near-duplicates removed. "
        f"Scene scan {scout_seconds:.1f}s, frame extract {extract_seconds:.1f}s. "
        "Highlights are chosen from those candidates and spread across the video. "
        "Ranking uses scene changes, sharpness, exposure, and difference. "
        "It does not decide that an event happened."
    )
    return kept, raw_count, removed, note


def _duration_hint(src: Path) -> float:
    from app.services.media import probe

    try:
        return float(probe(src).get("duration") or 0)
    except MediaError:
        return 0.0


def _scene_times(src: Path, profile: str, should_stop) -> list[float]:
    """Stream the video once and keep only scene-change timestamps."""
    threshold = PROFILES.get(profile, PROFILES["balanced"])["scene_threshold"]
    expr = f"gt(scene,{threshold:.2f})*(isnan(prev_selected_t)+gte(t-prev_selected_t,0.6))"
    cmd = [
        ffmpeg_bin(),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-i",
        str(src),
        "-an",
        "-vf",
        f"select='{expr}',showinfo",
        "-f",
        "null",
        "-",
    ]
    try:
        log = _run_ffmpeg(cmd, should_stop)
    except MediaError:
        return []
    return [float(match) for match in _PTS_TIME.findall(log)]


def _extract(src: Path, dest_dir: Path, times: list[float], should_stop) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not times:
        times = [0.0]
    expr = _select_expression(times)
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
        "-an",
        "-vf",
        f"select='{expr}',scale='min(1600,iw)':-2",
        "-fps_mode",
        "vfr",
        "-q:v",
        "3",
        str(pattern),
    ]
    _run_ffmpeg(cmd, should_stop)
    files = sorted(dest_dir.glob("frame_*.jpg"))
    if not files:
        raise MediaError("No frames could be read from this video.")
    return files


def _select_expression(times: list[float]) -> str:
    first, *rest = times
    parts = [f"gte(t,{first:.3f})*isnan(prev_selected_t)"]
    parts.extend(f"gte(t,{stamp:.3f})*lt(prev_selected_t,{stamp:.3f})" for stamp in rest)
    return "+".join(parts)


def _align_times(times: list[float], count: int) -> list[float]:
    if count <= 0:
        return []
    if len(times) == count:
        return list(times)
    if len(times) > count:
        return list(times[:count])
    padded = list(times)
    last = times[-1] if times else 0.0
    padded.extend([last] * (count - len(padded)))
    return padded


def _run_ffmpeg(cmd: list[str], should_stop) -> str:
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
    detail = "".join(err_parts)
    if proc.returncode != 0:
        raise MediaError((detail.strip() or "ffmpeg failed")[-400:])
    return detail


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
        scene_delta = 0.0
        scene_change = False
        if previous is not None:
            scene_delta = float(cv2.compareHist(previous, hist, cv2.HISTCMP_BHATTACHARYYA))
            if scene_delta >= scene_threshold:
                scene_index += 1
                scene_change = True
        previous = hist
        height, width = image.shape[:2]
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        exposure = 1.0 if 40 <= brightness <= 210 else 0.35 if 20 <= brightness <= 235 else 0.15
        sharp_n = min(sharpness / 180.0, 1.0)
        blur_penalty = 0.25 if sharpness < 12 else 0.0
        change = min(scene_delta / max(scene_threshold, 0.2), 1.0) if scene_change else 0.0
        score = 0.4 * sharp_n + 0.2 * exposure + 0.4 * change - blur_penalty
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
                scene_delta=round(scene_delta, 4),
                color=_color_signature(image),
                score=round(max(score, 0.0), 4),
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


def _color_signature(image: np.ndarray) -> tuple[int, int, int]:
    mean = image.reshape(-1, 3).mean(axis=0)
    return tuple(int(channel // 16) for channel in mean)  # type: ignore[return-value]


def _same_picture(left: FrameRecord, right: FrameRecord) -> bool:
    if _hamming(left.phash, right.phash) > HAMMING_DUP:
        return False
    return max(abs(left.color[index] - right.color[index]) for index in range(3)) <= 1


def _collapse_duplicates(records: list[FrameRecord]) -> tuple[list[FrameRecord], int]:
    clusters: list[list[FrameRecord]] = []
    for record in records:
        placed = False
        for cluster in clusters:
            if _same_picture(record, cluster[0]):
                cluster.append(record)
                placed = True
                break
        if not placed:
            clusters.append([record])
    kept: list[FrameRecord] = []
    for cluster in clusters:
        best = max(cluster, key=lambda item: (item.score, item.sharpness, -item.timestamp))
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
    """Give each slice of the timeline a highlight before filling leftovers."""
    if len(records) <= count:
        return list(records)
    span = max(duration, max(item.timestamp for item in records), 1.0)
    ordered = sorted(records, key=lambda item: (item.timestamp, item.image_path))
    selected: list[FrameRecord] = []
    used: set[int] = set()
    for index in range(count):
        start = span * index / count
        pool = [
            item
            for item in ordered
            if id(item) not in used and (item.timestamp >= start if index == count - 1 else start <= item.timestamp < span * (index + 1) / count)
        ]
        if not pool:
            continue
        pick = max(pool, key=lambda item: (item.scene_change, item.score, item.sharpness))
        selected.append(pick)
        used.add(id(pick))
    while len(selected) < count:
        rest = [item for item in ordered if id(item) not in used]
        if not rest:
            break
        pick = max(rest, key=lambda item: _spread_rank(item, selected, span))
        selected.append(pick)
        used.add(id(pick))
    return selected


def _spread_rank(candidate: FrameRecord, selected: list[FrameRecord], span: float) -> float:
    nearest = min(abs(candidate.timestamp - item.timestamp) for item in selected) / span
    distance = min(_hamming(candidate.phash, item.phash) for item in selected) / 64
    duplicate = 0.6 if distance <= HAMMING_DUP / 64 else 0.0
    scene = 0.35 if candidate.scene_change else 0.0
    return nearest + distance * 0.35 + scene + candidate.score * 0.1 - duplicate


def apply_highlight_count(records: list[FrameRecord], highlight_count: int, duration: float) -> None:
    _mark_selected(records, highlight_count, duration)


def _publish(incoming: Path, dest_dir: Path, records: list[FrameRecord]) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, Path, FrameRecord]] = []
    for index, record in enumerate(records, start=1):
        source = Path(record.image_path)
        temporary = dest_dir / f".new_{index:04d}.jpg"
        source.replace(temporary)
        staged.append((temporary, dest_dir / f"frame_{index:04d}.jpg", record))
    for old in dest_dir.glob("frame_*.jpg"):
        old.unlink()
    for temporary, target, record in staged:
        temporary.replace(target)
        record.image_path = str(target)
    shutil.rmtree(incoming, ignore_errors=True)


def _write_candidates(dest_dir: Path, profile: str, duration: float, records: list[FrameRecord]) -> None:
    payload = {
        "sampler": SAMPLER_ID,
        "profile": profile,
        "duration": round(duration, 3),
        "times": [record.timestamp for record in records],
    }
    (dest_dir / "candidates.json").write_text(json.dumps(payload), encoding="utf-8")
