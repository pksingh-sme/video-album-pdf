"""Turn selected frames into a story using only visible evidence.

A vision model is used one image at a time when a local Ollama model can see
pictures. Otherwise the text stays with measurements. It does not invent
people, places, or events.
"""

from __future__ import annotations

import json
import threading
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Moment, MomentReading, StoryNarrative, Storybook, utcnow
from app.services.ai import resolve_vision_model
from app.services.analyze import _dhash, _hamming
from app.services.jobs import acquire_job, job_should_stop
from app.services.settings_store import get_setting

import numpy as np
import cv2


def start_book_details(db: Session, book: Storybook, *, read_if_missing: bool = False, only: list[str] | None = None):
    """Suggest the title, subtitle, introduction, and closing from saved notes.

    Pictures are read only when this is the first pass and a frame has no note.
    Regenerating details never calls the vision model.
    """
    selected = db.scalars(
        select(Moment).where(Moment.storybook_id == book.id, Moment.selected.is_(True))
    ).first()
    if selected is None:
        raise ValueError("Select at least one frame before suggesting book details.")
    message = "Reading frames, then writing the book details" if read_if_missing else "Writing the title, subtitle, introduction, and closing"
    job = acquire_job(db, kind="details", message=message)
    threading.Thread(
        target=_book_details,
        args=(book.id, job.id, read_if_missing, tuple(only or ())),
        name=f"details-{book.id}",
        daemon=True,
    ).start()
    return job


def _book_details(storybook_id: int, job_id: str, read_if_missing: bool, only: tuple[str, ...] = ()) -> None:
    from app.services.story_writer import _fact, _style, apply_book_details, suggest_book_fields

    db = SessionLocal()
    try:
        book = db.get(Storybook, storybook_id)
        if book is None:
            _finish(db, job_id, "error", "Storybook is missing.")
            return
        moments = list(
            db.scalars(
                select(Moment)
                .where(Moment.storybook_id == book.id, Moment.selected.is_(True))
                .order_by(Moment.timestamp, Moment.id)
            ).all()
        )
        if not moments:
            _finish(db, job_id, "error", "Select at least one frame.")
            return
        readings = readings_for(db, [moment.id for moment in moments])
        missing = [moment for moment in moments if moment.id not in readings]
        if missing and not read_if_missing:
            _finish(
                db,
                job_id,
                "error",
                "These frames have no saved vision notes. Book details do not analyze pictures.",
            )
            return
        if missing:
            vision_model, _vision_note = resolve_vision_model(db)
            for index, moment in enumerate(moments, start=1):
                if job_should_stop(db, job_id):
                    _finish(db, job_id, "cancelled", "Book details cancelled.")
                    return
                _message(db, job_id, f"Reading frame {index} of {len(moments)}")
                _read_moment(db, moment, moments, vision_model)
            db.commit()
            readings = readings_for(db, [moment.id for moment in moments])
        _message(db, job_id, "Writing the title, subtitle, introduction, and closing")
        facts = [_fact(moment, readings.get(moment.id)) for moment in moments]
        suggestion = suggest_book_fields(db, facts, _style(book))
        written = apply_book_details(book, suggestion, set(only) or None)
        if not written:
            book.details_note = "Every requested book detail is locked, so nothing was replaced. Unlock a field to regenerate it."
        book.updated_at = utcnow()
        db.commit()
        if written:
            _finish(db, job_id, "done", "Review the title, subtitle, introduction, and closing.")
        else:
            _finish(db, job_id, "done", "Every book detail is locked, so nothing was replaced.")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _finish(db, job_id, "error", str(exc)[:400])
    finally:
        db.close()


def start_narration(db: Session, book: Storybook):
    selected = db.scalars(
        select(Moment).where(Moment.storybook_id == book.id, Moment.selected.is_(True))
    ).first()
    if selected is None:
        raise ValueError("Select at least one frame before writing the story.")
    job = acquire_job(db, kind="narrate", message="Reading the selected frames")
    threading.Thread(target=_run, args=(book.id, job.id), name=f"narrate-{book.id}", daemon=True).start()
    return job


def _run(storybook_id: int, job_id: str) -> None:
    db = SessionLocal()
    try:
        book = db.get(Storybook, storybook_id)
        if book is None:
            _finish(db, job_id, "error", "Storybook is missing.")
            return
        moments = list(
            db.scalars(
                select(Moment)
                .where(Moment.storybook_id == book.id, Moment.selected.is_(True))
                .order_by(Moment.timestamp, Moment.id)
            ).all()
        )
        if not moments:
            _finish(db, job_id, "error", "Select at least one frame.")
            return
        vision_model, vision_note = resolve_vision_model(db)
        readings = []
        for index, moment in enumerate(moments, start=1):
            if job_should_stop(db, job_id):
                _finish(db, job_id, "cancelled", "Story writing cancelled.")
                return
            _message(db, job_id, f"Reading frame {index} of {len(moments)}")
            readings.append(_read_moment(db, moment, moments, vision_model))
        if vision_model and any(reading.source == "vision" for reading in readings):
            _message(db, job_id, "Writing the essay")
            from app.services.story_writer import publish_story

            publish_story(db, book, moments, readings)
            db.commit()
            _finish(db, job_id, "done", "The essay is ready.")
            return
        chapters = _chapters(moments)
        text = _narrative(moments, readings, chapters, vision_model is not None)
        note = vision_note
        earlier = {
            (row.text or "").strip()
            for row in db.scalars(select(StoryNarrative).where(StoryNarrative.storybook_id == book.id)).all()
        }
        db.add(
            StoryNarrative(
                storybook_id=book.id,
                source="vision" if vision_model else "classical",
                model=vision_model or "",
                note=note,
                text=text,
                chapters=json.dumps(chapters),
                created_at=utcnow(),
            )
        )
        current = (book.description or "").strip()
        if not book.intro_locked and (not current or current in earlier):
            book.description = text
        book.updated_at = utcnow()
        db.commit()
        _finish(db, job_id, "done", "Story text is ready.")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _finish(db, job_id, "error", str(exc)[:400])
    finally:
        db.close()


def reread_moment(db: Session, moment: Moment) -> MomentReading:
    peers = list(
        db.scalars(
            select(Moment)
            .where(Moment.storybook_id == moment.storybook_id, Moment.selected.is_(True))
            .order_by(Moment.timestamp, Moment.id)
        ).all()
    )
    model, _note = resolve_vision_model(db)
    return _read_moment(db, moment, peers or [moment], model, force=True, replace_caption=True)


def _read_moment(
    db: Session,
    moment: Moment,
    peers: list[Moment],
    vision_model: str | None,
    force: bool = False,
    replace_caption: bool = False,
) -> MomentReading:
    path = Path(moment.image_path)
    stamp = path.stat().st_mtime_ns if path.is_file() else 0
    existing = db.scalars(select(MomentReading).where(MomentReading.moment_id == moment.id)).first()
    if existing is not None:
        try:
            cached = json.loads(existing.payload or "{}")
        except json.JSONDecodeError:
            cached = {}
        same = cached.get("mtime_ns") == stamp and existing.model == (vision_model or "") and existing.source == ("vision" if vision_model else "classical")
        if same and not force:
            return existing
    if vision_model and path.is_file():
        parsed = _ask_vision(db, vision_model, path, moment.timestamp)
        if parsed is not None:
            return _store(db, existing, moment, "vision", vision_model, parsed, stamp, replace_caption)
        parsed = _classical(moment, peers)
        parsed["vision_error"] = "The vision model did not return a usable description for this frame."
        return _store(db, existing, moment, "classical", vision_model, parsed, stamp, replace_caption)
    parsed = _classical(moment, peers)
    return _store(db, existing, moment, "classical", "", parsed, stamp, replace_caption)


def _store(db, existing, moment, source, model, parsed, stamp, replace_caption: bool = False) -> MomentReading:
    parsed["mtime_ns"] = stamp
    parsed["image_id"] = moment.id
    parsed["timestamp"] = moment.timestamp
    summary = _summary(parsed, moment)
    subject = parsed.get("subject") or "Not identified"
    row = existing or MomentReading(moment_id=moment.id, created_at=utcnow())
    row.source = source
    row.model = model
    row.subject = subject[:300]
    row.summary = summary[:800]
    row.confidence = parsed.get("confidence") or "measured"
    row.payload = json.dumps(parsed)
    if existing is None:
        db.add(row)
    locked = bool(getattr(moment, "caption_locked", False))
    if not locked and (replace_caption or not (moment.caption or "").strip()):
        moment.caption = summary[:280]
    db.flush()
    return row


def _summary(parsed: dict, moment: Moment) -> str:
    clock = _stamp(moment.timestamp)
    if parsed.get("source") == "classical":
        return (
            f"Frame at {clock}. {parsed.get('composition')} frame, {parsed.get('quality')} exposure, "
            f"dominant color {parsed.get('colors')}. "
            "Objects, actions, and surroundings were not identified."
        )
    parts = [parsed.get("subject") or ""]
    if parsed.get("activity") and parsed["activity"].lower() not in {"unknown", "not identified", ""}:
        parts.append(parsed["activity"])
    if parsed.get("environment") and parsed["environment"].lower() not in {"unknown", "not evident", ""}:
        parts.append(parsed["environment"])
    sentence = ". ".join(part.strip().rstrip(".") for part in parts if part.strip())
    return f"At {clock}. {sentence}." if sentence else f"At {clock}. The visible subject was not identified confidently."


def _classical(moment: Moment, peers: list[Moment]) -> dict:
    colors = "not measured"
    composition = "wide" if moment.width >= moment.height else "tall"
    quality = _quality(moment.sharpness, moment.brightness)
    path = Path(moment.image_path)
    if path.is_file():
        raw = np.fromfile(path, dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if image is not None:
            colors = _color_name(image)
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            own = _dhash(gray)
            nearest = None
            for peer in peers:
                if peer.id == moment.id or not peer.phash:
                    continue
                try:
                    distance = _hamming(own, int(peer.phash, 16))
                except ValueError:
                    continue
                nearest = distance if nearest is None else min(nearest, distance)
            uniqueness = "similar to another selected frame" if nearest is not None and nearest <= 10 else "visually distinct from the other selected frames"
        else:
            uniqueness = "not compared"
    else:
        uniqueness = "image file missing"
    return {
        "source": "classical",
        "subject": "Not identified",
        "secondary": [],
        "objects": [],
        "activity": "Not identified",
        "environment": "Not evident",
        "setting": "not evident",
        "colors": colors,
        "composition": composition,
        "quality": quality,
        "uniqueness": uniqueness,
        "tone": "not inferred",
        "details": f"Scene {moment.scene_index + 1}. {'Scene change. ' if moment.scene_change else ''}".strip(),
        "confidence": "measured",
        "description": "",
    }


def _quality(sharpness: float, brightness: float) -> str:
    clarity = "clear" if sharpness >= 80 else "soft" if sharpness < 20 else "moderate"
    light = "dark" if brightness < 40 else "bright" if brightness > 200 else "mid"
    return f"{clarity}, {light}"


def _color_name(image) -> str:
    mean = image.reshape(-1, 3).mean(axis=0)
    blue, green, red = (float(mean[0]), float(mean[1]), float(mean[2]))
    if max(red, green, blue) < 40:
        return "near black"
    if min(red, green, blue) > 200:
        return "near white"
    if red > green + 25 and red > blue + 25:
        return "red"
    if green > red + 15 and green > blue + 15:
        return "green"
    if blue > red + 15 and blue > green + 15:
        return "blue"
    if red > 140 and green > 110 and blue < 100:
        return "warm"
    return "muted"


def _ask_vision(db: Session, model: str, path: Path, timestamp: float) -> dict | None:
    del timestamp
    url = get_setting(db, "ollama_url").rstrip("/")
    limit = 384 if "moondream" in model.lower() else 768
    encoded = _shrink_jpeg(path, limit)
    if not encoded:
        return None
    # Moondream's local template is Question/Answer and its context is short.
    # A long prompt makes it repeat itself until the token cap, so the question stays small.
    prompts = [
        "What colors and shapes are visible? One sentence.",
        "What is the dominant color? One short sentence.",
    ]
    if "moondream" not in model.lower():
        prompts.insert(
            0,
            "Describe only what is visible, in two short sentences. If you cannot tell, say so. Do not name a person or a place.",
        )
    for prompt in prompts:
        sentence = _vision_sentence(url, model, prompt, encoded)
        if sentence:
            return {
                "source": "vision",
                "subject": sentence[:180],
                "secondary": [],
                "objects": [],
                "activity": "Not identified",
                "environment": "Not evident",
                "setting": "not evident",
                "colors": "",
                "composition": "",
                "details": sentence[:500],
                "tone": "not inferred",
                "confidence": "observation",
                "description": sentence[:500],
            }
    return None


def _vision_sentence(url: str, model: str, prompt: str, encoded: str) -> str:
    try:
        response = httpx.post(
            f"{url}/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "images": [encoded],
                "stream": False,
                "keep_alive": "10m",
                "options": {"temperature": 0, "num_predict": 48},
            },
            timeout=90.0,
        )
        response.raise_for_status()
        text = str(response.json().get("response") or "")
    except (httpx.HTTPError, ValueError):
        return ""
    return _clean_vision(text)


def _clean_vision(text: str) -> str:
    sentence = " ".join(text.replace("!", " ").split()).strip(" .")
    if len(sentence) < 8 or _repetitive(sentence):
        return ""
    return sentence[:500]


def _repetitive(text: str) -> bool:
    compact = "".join(text.split())
    if len(compact) < 12:
        return False
    for size in range(1, 8):
        unit = compact[:size]
        repeats = compact.count(unit)
        if unit and repeats >= 4 and repeats * size >= len(compact) * 0.7:
            return True
    return False


def _shrink_jpeg(path: Path, limit: int = 768) -> str | None:
    try:
        image = Image.open(path).convert("RGB")
    except OSError:
        return None
    image.thumbnail((limit, limit))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=70)
    import base64

    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _parse_json(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _as_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _chapters(moments: list[Moment]) -> list[dict]:
    groups: list[list[Moment]] = []
    current: list[Moment] = []
    for moment in moments:
        if current:
            gap = moment.timestamp - current[-1].timestamp
            if gap >= 8 or moment.scene_index != current[0].scene_index:
                groups.append(current)
                current = []
        current.append(moment)
    if current:
        groups.append(current)
    chapters = []
    for index, group in enumerate(groups, start=1):
        title = f"Chapter {index}  ·  {_stamp(group[0].timestamp)} – {_stamp(group[-1].timestamp)}"
        chapters.append({"title": title, "moment_ids": [moment.id for moment in group]})
    return chapters


def _narrative(moments: list[Moment], readings: list[MomentReading], chapters: list[dict], used_vision: bool) -> str:
    opening = (
        f"This story follows {len(moments)} frames in the order they appear, from {_stamp(moments[0].timestamp)} to {_stamp(moments[-1].timestamp)}. "
        f"They are grouped into {len(chapters)} {'chapter' if len(chapters) == 1 else 'chapters'} where the scene or the gap in time changes."
    )
    if not used_vision:
        limit = (
            " A vision model did not see these pictures, so the words stay with time, scene changes, and measured color and clarity."
        )
        return opening + limit
    observations = [reading.summary.strip() for reading in readings if reading.source == "vision" and reading.summary.strip()]
    if not observations:
        return opening + " The vision model did not return a confident description of these frames."
    body = " ".join(observations[:12])
    return (
        opening
        + " "
        + body
        + " These sentences repeat only what the vision model reported for each frame."
    )


def latest_narrative(db: Session, storybook_id: int) -> StoryNarrative | None:
    return db.scalars(
        select(StoryNarrative).where(StoryNarrative.storybook_id == storybook_id).order_by(StoryNarrative.id.desc())
    ).first()


def readings_for(db: Session, moment_ids: list[int]) -> dict[int, MomentReading]:
    if not moment_ids:
        return {}
    rows = db.scalars(select(MomentReading).where(MomentReading.moment_id.in_(moment_ids))).all()
    return {row.moment_id: row for row in rows}


def _stamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def _message(db: Session, job_id: str, message: str) -> None:
    from app.models import Job

    job = db.get(Job, job_id)
    if job is None:
        return
    job.message = message
    job.updated_at = utcnow()
    db.commit()


def _finish(db: Session, job_id: str, status: str, message: str) -> None:
    from app.models import Job

    job = db.get(Job, job_id)
    if job is None:
        return
    job.status = status
    job.message = message
    job.updated_at = utcnow()
    db.commit()
