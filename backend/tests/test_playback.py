"""Browser playback converts MOV files the player cannot decode. Originals stay put."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.media import ffprobe_bin, tool_path

FFMPEG = tool_path("ffmpeg")


def _run(args: list[str]) -> None:
    subprocess.run(args, check=True, timeout=60)


def _wait(client: TestClient, job_id: str) -> dict:
    deadline = time.time() + 40
    last = {}
    while time.time() < deadline:
        last = client.get(f"/api/jobs/{job_id}").json()
        if last["status"] in {"done", "error"}:
            return last
        time.sleep(0.15)
    raise AssertionError(last)


def test_mov_is_converted_and_mp4_is_not(tmp_path: Path):
    folder = tmp_path / "clips"
    folder.mkdir()
    mp4 = folder / "plain.mp4"
    mov = folder / "phone.mov"
    _run(
        [
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=0.6:size=160x120:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(mp4),
        ]
    )
    _run(
        [
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=duration=0.6:size=160x120:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6",
            "-c:v", "libx265", "-tag:v", "hvc1", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", str(mov),
        ]
    )
    original_size = mov.stat().st_size
    with TestClient(app) as client:
        job = _wait(client, client.post("/api/import", json={"path": str(folder)}).json()["id"])
        assert job["status"] == "done", job
        items = client.get("/api/videos").json()["items"]
        native = next(item for item in items if item["filename"] == "plain.mp4")
        phone = next(item for item in items if item["filename"] == "phone.mov")
        assert phone["video_codec"] == "hevc"
        direct = client.get(f"/api/videos/{native['id']}/stream", headers={"Range": "bytes=0-80"})
        assert direct.status_code == 206
        assert direct.headers["content-type"].startswith("video/mp4")
        played = client.get(f"/api/videos/{phone['id']}/stream")
        assert played.status_code == 200, played.text
        assert played.headers["content-type"].startswith("video/mp4")
        assert played.content[4:8] == b"ftyp"
        assert mov.stat().st_size == original_size
        copy = tmp_path / "played.mp4"
        copy.write_bytes(played.content)
        probe = subprocess.run(
            [ffprobe_bin(), "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(copy)],
            capture_output=True,
            check=False,
            timeout=20,
        )
        codecs = {line.strip() for line in probe.stdout.decode().splitlines() if line.strip()}
        assert "h264" in codecs
        assert "aac" in codecs
        assert "hevc" not in codecs
