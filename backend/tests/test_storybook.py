"""Storybook analysis and PDF export against a generated two-scene clip."""

from __future__ import annotations

import io
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app
from app.services.ai import _supports_images
from app.services.analyze import contain, plan_sample_times
from app.services.media import tool_path

FFMPEG = tool_path("ffmpeg")


def _client() -> TestClient:
    return TestClient(app)


def _two_scene(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "two-scene.mp4"
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x180:r=15:d=6",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=15:duration=2",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(dest),
        ],
        check=True,
        timeout=40,
    )
    return dest


def _wait(client: TestClient, job_id: str) -> dict:
    deadline = time.time() + 90
    last: dict = {}
    while time.time() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()
        if last["status"] in {"done", "error", "cancelled"}:
            return last
        time.sleep(0.2)
    raise AssertionError(f"job did not finish: {last}")


def test_sampling_cap_and_aspect_fit():
    times = plan_sample_times(7200, "quick")
    assert len(times) == 100
    assert times == sorted(times)
    gaps = [right - left for left, right in zip(times, times[1:])]
    assert min(gaps) >= 2
    short = plan_sample_times(26, "detailed")
    assert len(short) <= 13
    assert all(right - left >= 2 for left, right in zip(short, short[1:]))
    assert _supports_images("gemma3:270m") is False
    assert _supports_images("llava:7b") is True
    width, height = contain(100, 100, 160, 90)
    assert abs((width / height) - (160 / 90)) < 0.001
    assert width <= 100.01 and height <= 100.01
    wide, tall = contain(200, 80, 100, 100)
    assert abs(wide - tall) < 0.001
    assert wide <= 80.01


def test_storybook_analyze_edit_and_pdf(tmp_path: Path):
    source = _two_scene(tmp_path)
    before = source.stat()
    with _client() as client:
        imported = client.post("/api/import", json={"path": str(tmp_path)})
        assert imported.status_code == 200
        job = _wait(client, imported.json()["id"])
        assert job["status"] == "done"
        videos = client.get("/api/videos").json()["items"]
        video = next(item for item in videos if item["filename"] == "two-scene.mp4")
        created = client.post(
            "/api/storybooks",
            json={"video_id": video["id"], "title": "Two scenes", "profile": "balanced", "highlight_count": 6},
        )
        assert created.status_code == 200
        book_id = created.json()["id"]
        started = client.post(f"/api/storybooks/{book_id}/analyze")
        assert started.status_code == 200
        analysis = _wait(client, started.json()["id"])
        assert analysis["status"] == "done", analysis
        book = client.get(f"/api/storybooks/{book_id}").json()
        assert book["moments"]
        assert book["sample_count"] <= 100
        assert any(moment["scene_change"] for moment in book["moments"])
        assert book["duplicates_removed"] >= 1
        selected = [moment for moment in book["moments"] if moment["selected"]]
        assert 1 <= len(selected) <= 6
        duration = video["duration"]
        for moment in book["moments"]:
            assert 0 <= moment["timestamp"] <= duration + 0.6
            assert "interesting" not in " ".join(moment["reasons"]).lower()
            assert "representative" in moment["reasons"]
        cover = selected[0]
        edited = client.patch(f"/api/moments/{cover['id']}", json={"caption": "Red field", "is_cover": True})
        assert edited.status_code == 200
        reopened = client.get(f"/api/storybooks/{book_id}").json()
        saved = next(moment for moment in reopened["moments"] if moment["id"] == cover["id"])
        assert saved["caption"] == "Red field"
        assert saved["is_cover"] is True
        order = [moment["id"] for moment in reversed(reopened["moments"])]
        reordered = client.post(f"/api/storybooks/{book_id}/reorder", json={"moment_ids": order})
        assert reordered.status_code == 200
        assert [moment["id"] for moment in reordered.json()["moments"]] == order
        counted = client.patch(f"/api/storybooks/{book_id}", json={"highlight_count": 4})
        assert counted.status_code == 200
        assert sum(1 for moment in counted.json()["moments"] if moment["selected"]) <= 4
        for template in ("cinematic", "travel", "minimal", "contact"):
            for page_size in ("a4-portrait", "a4-landscape"):
                patched = client.patch(
                    f"/api/storybooks/{book_id}",
                    json={"template": template, "page_size": page_size, "quality": "screen"},
                )
                assert patched.status_code == 200
                rendered = client.post(f"/api/storybooks/{book_id}/render")
                assert rendered.status_code == 200, rendered.text
                body = rendered.json()
                assert body["page_count"] >= 4
                pdf = client.get(body["file_url"])
                assert pdf.status_code == 200
                assert pdf.content.startswith(b"%PDF")
                reader = PdfReader(io.BytesIO(pdf.content))
                assert len(reader.pages) == body["page_count"]
                box = reader.pages[0].mediabox
                if page_size == "a4-landscape":
                    assert float(box.width) > float(box.height)
                else:
                    assert float(box.height) > float(box.width)
        told_job = client.post(f"/api/storybooks/{book_id}/narrate")
        assert told_job.status_code == 200
        told = _wait(client, told_job.json()["id"])
        assert told["status"] == "done", told
        story = client.get(f"/api/storybooks/{book_id}").json()
        assert story["narrative"]["source"] == "classical"
        assert "vision" in story["narrative"]["note"].lower()
        selected_now = [moment for moment in story["moments"] if moment["selected"]]
        assert selected_now
        assert all(moment["reading"]["subject"] == "Not identified" for moment in selected_now)
        assert "person" not in story["narrative"]["text"].lower()
        client.patch(f"/api/storybooks/{book_id}", json={"template": "cinematic"})
        again = client.post(f"/api/storybooks/{book_id}/render")
        assert again.status_code == 200
        pdf = client.get(again.json()["file_url"])
        reader = PdfReader(io.BytesIO(pdf.content))
        words = "\n".join((page.extract_text() or "") for page in reader.pages)
        assert "Chapter" in words
        assert "not identified" in words.lower() or "vision model" in words.lower()
        after = source.stat()
        assert after.st_size == before.st_size
        assert after.st_mtime_ns == before.st_mtime_ns
        removed = client.delete(f"/api/storybooks/{book_id}")
        assert removed.status_code == 200
        assert client.get(f"/api/storybooks/{book_id}").status_code == 404
        assert source.is_file()
        assert client.get(f"/api/videos/{video['id']}").status_code == 200
