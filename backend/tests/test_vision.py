"""Vision-model detection. The live check uses a generated swatch, not a personal photo."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.services.ai import _supports_images


def test_text_model_is_not_shown_images():
    assert _supports_images("gemma3:270m") is False
    assert _supports_images("moondream:latest") is True
    with TestClient(app) as client:
        saved = client.put("/api/settings", json={"vision_model": "gemma3:270m"})
        assert saved.status_code == 200
        probed = client.post("/api/vision/test")
        assert probed.status_code == 200
        body = probed.json()
        assert body["ok"] is False
        assert "not a vision model" in body["detail"].lower()
        client.put("/api/settings", json={"vision_model": ""})


def test_moondream_describes_a_generated_swatch():
    try:
        tags = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3.0)
        tags.raise_for_status()
        names = [item.get("name") for item in tags.json().get("models") or []]
    except httpx.HTTPError:
        names = []
    assert "moondream:latest" in names
    with TestClient(app) as client:
        saved = client.put("/api/settings", json={"vision_model": "moondream:latest"})
        assert saved.status_code == 200
        probed = client.post("/api/vision/test")
        assert probed.status_code == 200, probed.text
        body = probed.json()
        assert body["ok"] is True, body
        assert body["model"] == "moondream:latest"
        assert body["observation"].strip()
        client.put("/api/settings", json={"vision_model": ""})
