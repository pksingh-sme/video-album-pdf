"""Full-duration discovery, highlight balance, cache reuse, and a failed rerun."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.analyze import FrameRecord, apply_highlight_count, candidate_times, plan_sample_times
from app.services.media import MediaError, tool_path

FFMPEG = tool_path("ffmpeg")


def _client() -> TestClient:
    return TestClient(app)


def _wait(client: TestClient, job_id: str, seconds: int = 180) -> dict:
    deadline = time.time() + seconds
    last: dict = {}
    while time.time() < deadline:
        last = client.get(f"/api/jobs/{job_id}").json()
        if last["status"] in {"done", "error", "cancelled"}:
            return last
        time.sleep(0.2)
    raise AssertionError(f"job did not finish: {last}")


def _color_clip(folder: Path, parts: list[tuple[str, int]], name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / name
    command = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
    for kind, duration in parts:
        source = f"testsrc=size=320x180:rate=12:duration={duration}" if kind == "testsrc" else f"color=c={kind}:s=320x180:r=12:d={duration}"
        command.extend(["-f", "lavfi", "-i", source])
    filters = "".join(f"[{index}:v]" for index in range(len(parts)))
    command.extend(
        [
            "-filter_complex",
            f"{filters}concat=n={len(parts)}:v=1:a=0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(dest),
        ]
    )
    subprocess.run(command, check=True, timeout=90)
    return dest


def _open_story(client: TestClient, folder: Path, filename: str, title: str, highlights: int) -> tuple[dict, dict]:
    imported = client.post("/api/import", json={"path": str(folder)})
    assert imported.status_code == 200
    assert _wait(client, imported.json()["id"], 60)["status"] == "done"
    video = next(item for item in client.get("/api/videos").json()["items"] if item["filename"] == filename)
    created = client.post(
        "/api/storybooks",
        json={"video_id": video["id"], "title": title, "profile": "balanced", "highlight_count": highlights},
    )
    assert created.status_code == 200
    book_id = created.json()["id"]
    started = client.post(f"/api/storybooks/{book_id}/analyze")
    assert started.status_code == 200
    done = _wait(client, started.json()["id"])
    assert done["status"] == "done", done
    return video, client.get(f"/api/storybooks/{book_id}").json()


def test_candidate_grid_reaches_a_late_scene_and_later_frames_are_not_crowded_out():
    times = candidate_times(240, "balanced", [230.0])
    assert times[0] < 2
    assert max(times) > 220
    assert any(abs(stamp - 230) < 1.5 for stamp in times)
    assert len(times) <= 72
    assert times == sorted(times)
    early = [
        FrameRecord(
            timestamp=float(index),
            image_path=f"early-{index}.jpg",
            width=10,
            height=10,
            phash=index + 1,
            sharpness=80,
            brightness=120,
            scene_index=0,
            scene_change=index == 0,
            score=0.9,
        )
        for index in range(24)
    ]
    late = FrameRecord(
        timestamp=400,
        image_path="late.jpg",
        width=10,
        height=10,
        phash=900,
        sharpness=40,
        brightness=80,
        scene_index=3,
        scene_change=True,
        score=0.3,
    )
    records = [*early, late]
    apply_highlight_count(records, 4, 420)
    chosen = [item for item in records if item.selected]
    assert len(chosen) == 4
    assert any(item.timestamp >= 400 for item in chosen)


def test_long_video_highlights_include_the_opening_and_the_ending(tmp_path: Path):
    source = _color_clip(
        tmp_path,
        [("black", 90), ("navy", 60), ("white", 60), ("red", 30)],
        "full-span.mp4",
    )
    before = source.stat()
    with _client() as client:
        video, book = _open_story(client, tmp_path, source.name, "Full span", 4)
        duration = float(video["duration"])
        assert duration > 220
        moments = book["moments"]
        selected = [moment for moment in moments if moment["selected"]]
        assert book["sample_count"] <= 80
        assert book["duplicates_removed"] >= 1
        assert any(moment["scene_change"] for moment in moments)
        assert min(moment["timestamp"] for moment in selected) < 40
        assert max(moment["timestamp"] for moment in selected) > duration * 0.85
        assert min(moment["brightness"] for moment in moments) < 40
        assert max(moment["brightness"] for moment in moments) > 200
        assert "Scene scan" in book["analysis_note"]
        assert "full" in book["analysis_note"].lower()
        data_dir = Path(client.get("/api/settings").json()["data_dir"])
        cache = data_dir / "storybooks" / str(book["id"]) / "frames" / "candidates.json"
        payload = json.loads(cache.read_text(encoding="utf-8"))
        assert payload["sampler"] == "cover2"
        assert "selected" not in payload
        assert payload["times"][0] < 5
        assert payload["times"][-1] > duration * 0.85
    after = source.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns


def test_highlight_count_and_writing_style_reuse_candidates_and_a_failed_pass_keeps_them(tmp_path: Path, monkeypatch):
    source = _color_clip(tmp_path, [("green", 4), ("blue", 4), ("yellow", 4)], "three-colors.mp4")
    before = source.stat()
    with _client() as client:
        _video, book = _open_story(client, tmp_path, source.name, "Three colors", 6)
        stamps = [moment["timestamp"] for moment in book["moments"]]
        assert len([moment for moment in book["moments"] if moment["selected"]]) >= 3
        started = time.perf_counter()
        again = client.post(f"/api/storybooks/{book['id']}/analyze")
        reused = _wait(client, again.json()["id"], 30)
        elapsed = time.perf_counter() - started
        assert reused["status"] == "done", reused
        assert elapsed < 5
        opened = client.get(f"/api/storybooks/{book['id']}").json()
        assert opened["moments"]
        assert sorted(moment["timestamp"] for moment in opened["moments"]) == sorted(stamps)
        assert "not read again" in opened["analysis_note"].lower()
        counted = client.patch(f"/api/storybooks/{book['id']}", json={"highlight_count": 2})
        assert counted.status_code == 200
        narrowed = counted.json()
        assert sorted(moment["timestamp"] for moment in narrowed["moments"]) == sorted(stamps)
        assert sum(1 for moment in narrowed["moments"] if moment["selected"]) <= 2
        styled = client.patch(f"/api/storybooks/{book['id']}", json={"writing_style": "travel", "writing_length": "concise"})
        assert styled.status_code == 200
        assert styled.json()["sample_count"] == opened["sample_count"]
        assert sorted(moment["timestamp"] for moment in styled.json()["moments"]) == sorted(stamps)

        def _fail(*_args, **_kwargs):
            raise MediaError("stopped for the test")

        monkeypatch.setattr("app.services.story_service.analyze_file", _fail)
        client.patch(f"/api/storybooks/{book['id']}", json={"profile": "detailed"})
        failed = client.post(f"/api/storybooks/{book['id']}/analyze")
        result = _wait(client, failed.json()["id"], 30)
        assert result["status"] == "error"
        kept = client.get(f"/api/storybooks/{book['id']}").json()
        assert sorted(moment["timestamp"] for moment in kept["moments"]) == sorted(stamps)
        image = client.get(kept["moments"][0]["image_url"])
        assert image.status_code == 200
        assert image.content[:2] == b"\xff\xd8"
    after = source.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns


def test_plan_still_matches_the_documented_short_and_long_bounds():
    long = plan_sample_times(7200, "quick")
    short = plan_sample_times(8, "balanced")
    assert long[0] == 0 and long[-1] > 7000
    assert short[0] == 0 and short[-1] > 6
