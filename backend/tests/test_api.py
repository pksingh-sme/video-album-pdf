"""End-to-end library workflows against a generated clip, not personal media."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import media

FFMPEG = media.tool_path("ffmpeg")


def _client() -> TestClient:
    return TestClient(app)


def _make_clip(folder: Path, name: str = "clip.mp4") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / name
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
            "testsrc=duration=2:size=320x180:rate=15",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(dest),
        ],
        check=True,
        timeout=40,
    )
    return dest


def _wait_job(client: TestClient, job_id: str) -> dict:
    deadline = time.time() + 40
    last = {}
    while time.time() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()
        if last["status"] in {"done", "error"}:
            return last
        time.sleep(0.15)
    raise AssertionError(f"import did not finish: {last}")


def test_health_and_settings():
    with _client() as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["ffmpeg"] is True
        assert body["ffprobe"] is True
        settings = client.get("/api/settings")
        assert settings.status_code == 200
        assert settings.json()["ollama_url"].startswith("http://127.0.0.1")
        rejected = client.put("/api/settings", json={"ollama_url": "https://example.com"})
        assert rejected.status_code == 400


def test_import_playback_album_tag_and_remove(tmp_path: Path):
    clip = _make_clip(tmp_path / "incoming", "holiday.mp4")
    _make_clip(tmp_path / "incoming" / "nested", "second.mp4")
    with _client() as client:
        missing = client.post("/api/import", json={"path": str(tmp_path / "nope")})
        assert missing.status_code == 400

        started = client.post("/api/import", json={"path": str(tmp_path / "incoming")})
        assert started.status_code == 200
        job = _wait_job(client, started.json()["id"])
        assert job["status"] == "done"
        assert job["done"] == 2
        assert job["failed"] == 0

        again = client.post("/api/import", json={"path": str(tmp_path / "incoming")})
        assert again.status_code == 200
        duplicate = _wait_job(client, again.json()["id"])
        assert duplicate["skipped"] == 2
        assert duplicate["done"] == 0

        listed = client.get("/api/videos", params={"q": "holiday", "sort": "title"})
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["total"] == 1
        video = payload["items"][0]
        assert video["width"] == 320
        assert video["height"] == 180
        assert 1.5 <= video["duration"] <= 2.5
        assert video["video_codec"] == "h264"
        assert video["missing"] is False
        assert video["brightness"] > 5
        assert video["accent_color"].startswith("#")
        assert Path(clip).is_file()

        thumb = client.get(video["thumbnail_url"])
        assert thumb.status_code == 200
        assert thumb.content[:2] == b"\xff\xd8"

        partial = client.get(f"/api/videos/{video['id']}/stream", headers={"Range": "bytes=0-80"})
        assert partial.status_code == 206
        assert partial.content

        renamed = client.patch(f"/api/videos/{video['id']}", json={"title": "Harbor lights", "favorite": True, "description": "Test pattern"})
        assert renamed.status_code == 200
        assert renamed.json()["favorite"] is True

        favorites = client.get("/api/videos", params={"favorite": True})
        assert favorites.json()["total"] == 1

        tagged = client.post(f"/api/videos/{video['id']}/tags", json={"name": "Travel"})
        assert tagged.status_code == 200
        tag_id = tagged.json()["tags"][0]["id"]
        by_tag = client.get("/api/videos", params={"tag_id": tag_id})
        assert by_tag.json()["total"] == 1
        found = client.get("/api/videos", params={"q": "travel"})
        assert found.json()["total"] == 1

        album = client.post("/api/albums", json={"name": "Summer", "description": "Warm clips"})
        assert album.status_code == 200
        album_id = album.json()["id"]
        added = client.post(f"/api/albums/{album_id}/videos", json={"video_id": video["id"]})
        assert added.json()["video_count"] == 1
        in_album = client.get("/api/videos", params={"album_id": album_id})
        assert in_album.json()["total"] == 1

        described = client.post(f"/api/videos/{video['id']}/describe")
        assert described.status_code in {200, 503}
        if described.status_code == 200:
            body = described.json()
            assert body["description"].strip()
            assert body["mode"] in {"vision", "metadata"}
            assert body["model"]

        removed = client.delete(f"/api/videos/{video['id']}")
        assert removed.status_code == 200
        assert removed.json()["source_kept"] == str(clip.resolve())
        assert clip.is_file()
        assert client.get(f"/api/videos/{video['id']}").status_code == 404


def test_qsv_probe_returns():
    available, detail = media.test_qsv(force=True)
    assert isinstance(available, bool)
    assert isinstance(detail, str) and detail
