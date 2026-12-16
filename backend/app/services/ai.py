"""Optional descriptions through a local Ollama server. No cloud calls."""

from __future__ import annotations

import base64
import os
from io import BytesIO
from pathlib import Path

from PIL import Image

import httpx
from sqlalchemy.orm import Session

from app.models import Video
from app.services.media import frame_jpeg
from app.services.settings_store import get_setting

class AiError(RuntimeError):
    pass


_VISION_HINTS = (
    "llava",
    "moondream",
    "minicpm-v",
    "vision",
    "qwen2.5vl",
    "qwen3-vl",
    "gemma3:4b",
    "gemma3:12b",
    "gemma3:27b",
    "llama3.2-vision",
)


def _supports_images(model: str) -> bool:
    name = model.lower()
    return any(hint in name for hint in _VISION_HINTS)


def vision_model_names(models: list[str]) -> list[str]:
    return [name for name in models if _supports_images(name)]


def resolve_vision_model(db: Session) -> tuple[str | None, str]:
    """Pick a local vision model. An empty setting uses the first one installed."""
    reachable, models, _configured, detail = ollama_status(db)
    requested = get_setting(db, "vision_model").strip()
    installed = vision_model_names(models)
    if not requested:
        if os.environ.get("VIDEOALBUM_NO_VISION_AUTO", "").strip() in {"1", "true", "yes"}:
            return None, (
                "Visual AI is unavailable because no vision model is configured. "
                "The story uses timestamps, scene changes, and measured brightness and clarity. "
                "Nothing here was invented."
            )
        if not reachable:
            return None, f"Ollama is not reachable ({detail}). The story uses measurements only."
        if not installed:
            return None, (
                "No vision model is installed. gemma3:270m can only read text, so it is not shown frames. "
                "The story uses measurements only. No model was downloaded."
            )
        return installed[0], f"Each selected frame is read by the local model {installed[0]}."
    if not _supports_images(requested):
        return None, (
            f"'{requested}' is not a vision model, so it is not shown any frames. "
            "The story uses measurements only."
        )
    if not reachable:
        return None, f"Ollama is not reachable ({detail}). The story uses measurements only."
    if requested not in models:
        found = ", ".join(models) or "none"
        return None, (
            f"Vision model '{requested}' is not installed. Installed models: {found}. "
            "The story uses measurements only. No model was downloaded."
        )
    return requested, f"Each selected frame is read by the local model {requested}."


def test_vision(db: Session) -> dict:
    """Send one generated swatch to the local vision model. No personal image is used."""
    model, note = resolve_vision_model(db)
    if os.environ.get("VIDEOALBUM_NO_VISION_AUTO", "").strip() in {"1", "true", "yes"} and not get_setting(db, "vision_model").strip():
        model = None
    if not model:
        return {"ok": False, "model": "", "detail": note, "observation": ""}
    if not _supports_images(model):
        return {"ok": False, "model": model, "detail": f"'{model}' cannot see images.", "observation": ""}
    image = Image.new("RGB", (96, 96), (210, 40, 36))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=80)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    url = get_setting(db, "ollama_url").rstrip("/")
    prompt = (
        "What is the dominant color of this image? Answer in one short sentence. "
        "Do not name a person or a place."
    )
    try:
        response = httpx.post(
            f"{url}/api/chat",
            json={
                "model": model,
                "stream": False,
                "messages": [{"role": "user", "content": prompt, "images": [encoded]}],
                "options": {"temperature": 0.1},
            },
            timeout=120.0,
        )
        response.raise_for_status()
        text = str((response.json().get("message") or {}).get("content") or "").strip()
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "model": model, "detail": f"Vision test failed: {exc}", "observation": ""}
    if not text:
        return {"ok": False, "model": model, "detail": "The vision model returned an empty reply.", "observation": ""}
    return {"ok": True, "model": model, "detail": "The local vision model described a generated color swatch.", "observation": text[:500]}


def ollama_status(db: Session) -> tuple[bool, list[str], str, str]:
    url = get_setting(db, "ollama_url").rstrip("/")
    model = get_setting(db, "ollama_model").strip() or "gemma3:270m"
    try:
        response = httpx.get(f"{url}/api/tags", timeout=3.0)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:  # noqa: BLE001 — surface any local connection problem to the UI
        return False, [], model, str(exc)
    models = []
    for item in payload.get("models") or []:
        name = item.get("name")
        if name:
            models.append(str(name))
    return True, models, model, "ready"


def describe_video(db: Session, video: Video) -> tuple[str, str, str]:
    reachable, models, model, detail = ollama_status(db)
    if not reachable:
        raise AiError(f"Ollama is not reachable at {get_setting(db, 'ollama_url')}. {detail}")
    if model not in models:
        installed = ", ".join(models) or "none"
        raise AiError(f"Model '{model}' is not installed locally. Installed models: {installed}.")

    meta = (
        f"Filename: {video.filename}\n"
        f"Title: {video.title}\n"
        f"Duration seconds: {video.duration:.1f}\n"
        f"Resolution: {video.width}x{video.height}\n"
        f"Video codec: {video.video_codec or 'unknown'}\n"
        f"Audio codec: {video.audio_codec or 'unknown'}\n"
        f"User notes: {video.description or '(none)'}\n"
    )
    frames = _sample_frames(video) if _supports_images(model) else []
    url = get_setting(db, "ollama_url").rstrip("/")
    if frames:
        vision_prompt = (
            "You are labeling a private local video album. Describe what is visible in these frames "
            "in 2 or 3 sentences. Do not invent dialogue, places, or people you cannot see. "
            "No preamble.\n\n"
            + meta
        )
        text = _chat(url, model, vision_prompt, frames)
        if text:
            return text, "vision", model

    text_prompt = (
        "Write 2 sentences a person could use as a library note for this video. "
        "Use only the metadata below. Do not invent scenes, people, or places. No preamble.\n\n"
        + meta
    )
    text = _chat(url, model, text_prompt, None)
    if not text:
        raise AiError("Ollama returned an empty description")
    return text, "metadata", model


def _sample_frames(video: Video) -> list[str]:
    path = Path(video.path)
    if not path.is_file():
        return []
    duration = video.duration or 0
    stamps = [duration * part for part in (0.2, 0.5, 0.8)] if duration > 0.3 else [0.0]
    encoded: list[str] = []
    for stamp in stamps:
        blob = frame_jpeg(path, stamp)
        if blob:
            encoded.append(base64.b64encode(blob).decode("ascii"))
    return encoded


def _chat(url: str, model: str, content: str, images: list[str] | None) -> str | None:
    message: dict = {"role": "user", "content": content}
    if images:
        message["images"] = images
    try:
        response = httpx.post(
            f"{url}/api/chat",
            json={"model": model, "stream": False, "messages": [message]},
            timeout=90.0,
        )
    except httpx.HTTPError as exc:
        if images:
            return None
        raise AiError(f"Ollama request failed: {exc}") from exc
    if response.status_code >= 400:
        if images:
            return None
        raise AiError(response.text[:400] or "Ollama rejected the request")
    try:
        body = response.json()
    except ValueError as exc:
        raise AiError("Ollama returned invalid JSON") from exc
    text = str((body.get("message") or {}).get("content") or "").strip()
    return text or None
