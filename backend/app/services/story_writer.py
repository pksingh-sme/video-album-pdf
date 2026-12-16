"""Turn vision notes into an essay. The writer never sees the image.

A small text model is asked for a draft. The draft is kept only when it stays
inside the vision notes. Otherwise the essay is arranged from those notes.
"""

from __future__ import annotations

import json
import os
import re
import threading

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Moment, MomentReading, StoryNarrative, Storybook, utcnow
from app.services.ai import ollama_status
from app.services.jobs import acquire_job
from app.services.settings_store import get_setting

STYLES = ("essay", "travel", "cinematic", "memories", "nature", "documentary")
LENGTHS = ("concise", "standard", "detailed")

STYLE_LABELS = {
    "essay": "Elegant Photo Essay",
    "travel": "Travel Magazine",
    "cinematic": "Cinematic Narrative",
    "memories": "Personal Memories",
    "nature": "Nature & Discovery",
    "documentary": "Documentary",
}

_SMALL = {"a", "an", "the", "of", "and", "with", "in", "on", "for", "to", "from"}
_STOP = _SMALL | {
    "this", "that", "these", "those", "was", "were", "are", "is", "be", "it", "its",
    "not", "but", "or", "as", "at", "by", "into", "over", "under", "than", "then",
    "there", "their", "they", "what", "when", "where", "which", "who", "frame",
    "photograph", "image", "picture", "scene", "video",
}
_BANNED = (
    "this image",
    "this picture",
    "in this picture",
    "the image shows",
    "this frame shows",
    "fragility",
    "poignant",
    "tapestry",
    "breathtaking",
    "sense of wonder",
    "reminder of",
    "beauty and",
    "journey of",
)
_PAD = (
    "the scene has not changed",
    "the scene continues",
    "the scene remains",
    "remains unchanged",
    "recurring visible",
    "nothing further is visible",
    "nothing further is named",
    "the notes end there",
    "a collection of colors",
    "a collection of colours",
    "collection of shapes",
)
_FLOURISH = (
    "mesmeriz",
    "shimmer",
    "dance",
    "intertwin",
    "vibrant",
    "unfold",
    "harmony",
    "invites the viewer",
    "beauty",
    "appreciate",
    "canvas",
    "everyday",
    "unify",
    "bold and",
)


def publish_story(db: Session, book: Storybook, moments: list[Moment], readings: list[MomentReading]) -> StoryNarrative:
    facts = [_fact(moment, reading) for moment, reading in zip(moments, readings)]
    draft = compose(db, facts, _style(book), _length(book))
    earlier = {
        (row.text or "").strip()
        for row in db.scalars(select(StoryNarrative).where(StoryNarrative.storybook_id == book.id)).all()
    }
    chapters = _merge_chapters(draft["chapters"], _stored_chapters(db, book.id), None)
    _apply(book, moments, draft, earlier, scope="all")
    draft["chapters"] = chapters
    row = StoryNarrative(
        storybook_id=book.id,
        source="editorial",
        model=draft["model"],
        note=draft["note"],
        text=book.description or draft["introduction"],
        chapters=_chapters_json(draft),
        created_at=utcnow(),
    )
    db.add(row)
    book.updated_at = utcnow()
    db.flush()
    return row


def start_rewrite(db: Session, book: Storybook, *, moment_id: int | None = None, chapter_index: int | None = None):
    narrative = _latest(db, book.id)
    if narrative is None:
        raise ValueError("Write the story before rewriting a passage.")
    if moment_id is not None:
        moment = db.get(Moment, moment_id)
        if moment is None or moment.storybook_id != book.id:
            raise ValueError("Photograph not found in this story.")
        title_locked = bool(getattr(moment, "title_locked", False))
        story_locked = bool(getattr(moment, "story_locked", False))
        if title_locked and story_locked:
            raise ValueError("The title and story are locked. Unlock one before rewriting.")
    job = acquire_job(db, kind="narrate", message="Rewriting the essay")
    threading.Thread(
        target=_rewrite,
        args=(book.id, job.id, moment_id, chapter_index),
        name=f"rewrite-{book.id}",
        daemon=True,
    ).start()
    return job


def update_chapter(db: Session, book: Storybook, index: int, *, title: str | None, opening: str | None, locked: bool | None) -> None:
    narrative = _latest(db, book.id)
    if narrative is None:
        raise ValueError("Write the story before editing a chapter.")
    import json

    try:
        chapters = json.loads(narrative.chapters or "[]")
    except json.JSONDecodeError:
        chapters = []
    if not isinstance(chapters, list) or index < 0 or index >= len(chapters):
        raise ValueError("Chapter not found.")
    chapter = chapters[index]
    if title is not None:
        chapter["title"] = title.strip()[:120] or chapter.get("title") or "Untitled passage"
        chapter["locked"] = True
    if opening is not None:
        chapter["opening"] = opening.strip()[:1200]
        chapter["locked"] = True
    if locked is not None:
        chapter["locked"] = bool(locked)
    narrative.chapters = json.dumps(chapters)
    book.updated_at = utcnow()


def suggest_book_fields(db: Session, facts: list[dict], style: str) -> dict:
    """Title, subtitle, introduction, and closing only. No photograph text and no images."""
    photos = [_local_photo(fact, facts, index, style, "detailed") for index, fact in enumerate(facts)]
    local = _local_book(photos, facts, style)
    plan = build_plan(facts)
    chosen, installed, detail = _writer(db)
    parsed = _ask_book(db, chosen, photos, style, plan) if chosen and chosen in installed else None
    evidence = " ".join(photo["evidence"] for photo in photos)
    kept = bool(parsed and _acceptable(parsed, evidence))
    source = parsed if kept else local
    return {
        "title": (source.get("title") or local["title"] or "").strip(),
        "subtitle": (source.get("subtitle") or local["subtitle"] or "").strip(),
        "introduction": (source.get("introduction") or local["introduction"] or "").strip(),
        "closing": (source.get("closing") or local["closing"] or "").strip(),
        "model": chosen or "",
        "note": "Book details only. " + _note(chosen, detail, 1 if kept else 0, 1),
        "plan": plan,
    }


def apply_book_details(book: Storybook, suggestion: dict, only: set[str] | None = None) -> list[str]:
    """Fill unlocked book details. Locked text and every photograph stay as they are."""
    written: list[str] = []
    wanted = only or {"title", "subtitle", "introduction", "closing"}
    title = (suggestion.get("title") or "").strip()
    if "title" in wanted and not book.title_locked and title:
        book.title = title[:180]
        written.append("title")
    subtitle = (suggestion.get("subtitle") or "").strip()
    if "subtitle" in wanted and not book.subtitle_locked and subtitle:
        book.subtitle = subtitle[:180]
        written.append("subtitle")
    introduction = (suggestion.get("introduction") or "").strip()
    if "introduction" in wanted and not book.intro_locked and introduction:
        book.description = introduction[:4000]
        written.append("introduction")
    closing = (suggestion.get("closing") or "").strip()
    if "closing" in wanted and not book.closing_locked and closing:
        book.closing = closing[:2000]
        written.append("closing")
    if written:
        book.details_state = "review"
    book.details_note = suggestion.get("note") or ""
    return written


def approve_book_details(book: Storybook) -> None:
    if not (book.title or "").strip():
        raise ValueError("Add a title before using these details.")
    book.title_locked = True
    book.subtitle_locked = True
    book.intro_locked = True
    book.closing_locked = True
    book.details_state = "approved"
    book.updated_at = utcnow()


def compose(db: Session, facts: list[dict], style: str, length: str, model: str | None = None) -> dict:
    photos = [_local_photo(fact, facts, index, style, length) for index, fact in enumerate(facts)]
    book = _local_book(photos, facts, style)
    plan = build_plan(facts)
    chosen, installed, detail = _writer(db)
    if model:
        chosen = model if model in installed else ""
        if model not in installed:
            detail = f"Writer '{model}' is not installed. Nothing was downloaded."
    accepted = 0
    if chosen and chosen in installed:
        for photo in photos:
            parsed = _ask_photo(db, chosen, photo, style, length, plan)
            if parsed and _acceptable(parsed, photo["evidence"]):
                photo["title"] = _usable_title(parsed["title"], photo["evidence"])
                photo["caption"] = parsed["caption"] or photo["caption"]
                photo["body"] = parsed["body"]
                accepted += 1
        parsed_book = _ask_book(db, chosen, photos, style, plan)
        if parsed_book and _acceptable(parsed_book, " ".join(photo["evidence"] for photo in photos)):
            book.update(parsed_book)
            accepted += 1
    book["photos"] = photos
    book["model"] = chosen or ""
    book["plan"] = plan
    book["note"] = _note(chosen, detail, accepted, len(photos) + 1)
    return book


def _rewrite(storybook_id: int, job_id: str, moment_id: int | None, chapter_index: int | None) -> None:
    from app.services.story_ai import _finish, _message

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
        readings = _readings(db, moments)
        _message(db, job_id, "Rewriting from the saved vision notes")
        facts = [_fact(moment, readings.get(moment.id)) for moment in moments]
        draft = compose(db, facts, _style(book), _length(book))
        stored = _stored_chapters(db, book.id)
        only = _targets(draft, moment_id, chapter_index, stored)
        earlier = {
            (row.text or "").strip()
            for row in db.scalars(select(StoryNarrative).where(StoryNarrative.storybook_id == book.id)).all()
        }
        scope = "moment" if moment_id is not None else "chapter" if chapter_index is not None else "all"
        _apply(book, moments, draft, earlier, scope=scope, only_ids=only)
        chapters = stored if scope == "moment" else _merge_chapters(draft["chapters"], stored, chapter_index)
        db.add(
            StoryNarrative(
                storybook_id=book.id,
                source="editorial",
                model=draft["model"],
                note=draft["note"],
                text=book.description or draft["introduction"],
                chapters=_dump(chapters),
                created_at=utcnow(),
            )
        )
        book.updated_at = utcnow()
        db.commit()
        _finish(db, job_id, "done", "The essay has been rewritten.")
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        _finish(db, job_id, "error", str(exc)[:400])
    finally:
        db.close()


def _targets(draft, moment_id, chapter_index, stored: list[dict]) -> set[int] | None:
    if moment_id is not None:
        return {moment_id}
    if chapter_index is None:
        return None
    chapters = stored or draft["chapters"]
    if chapter_index < 0 or chapter_index >= len(chapters):
        raise ValueError("Chapter not found.")
    if chapters[chapter_index].get("locked"):
        raise ValueError("This chapter is locked. Unlock it before rewriting.")
    return set(chapters[chapter_index].get("moment_ids") or [])


def _apply(
    book: Storybook,
    moments: list[Moment],
    draft: dict,
    earlier: set[str],
    *,
    scope: str,
    only_ids: set[int] | None = None,
) -> None:
    by_id = {moment.id: moment for moment in moments}
    for photo in draft["photos"]:
        moment = by_id.get(photo["moment_id"])
        if moment is None:
            continue
        if only_ids is not None and moment.id not in only_ids:
            continue
        if not bool(getattr(moment, "title_locked", False)):
            moment.essay_title = photo["title"][:160]
        if not bool(getattr(moment, "story_locked", False)):
            moment.essay_body = photo["body"][:2500]
        if not moment.caption_locked and not (moment.caption or "").strip():
            moment.caption = photo["caption"][:280]
    if scope != "all":
        return
    if not book.title_locked and not (book.title or "").strip():
        book.title = draft["title"][:180]
    if not book.subtitle_locked:
        book.subtitle = draft["subtitle"][:180]
    current = (book.description or "").strip()
    if not book.intro_locked and (not current or current in earlier):
        book.description = draft["introduction"]
    if not book.closing_locked:
        book.closing = draft["closing"]


def _stored_chapters(db: Session, storybook_id: int) -> list[dict]:
    import json

    row = _latest(db, storybook_id)
    if row is None:
        return []
    try:
        value = json.loads(row.chapters or "[]")
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []


def _merge_chapters(fresh: list[dict], previous: list[dict], chapter_index: int | None) -> list[dict]:
    if chapter_index is not None and previous:
        updated = [dict(chapter) for chapter in previous]
        if 0 <= chapter_index < len(fresh) and chapter_index < len(updated) and not updated[chapter_index].get("locked"):
            updated[chapter_index]["title"] = fresh[chapter_index]["title"]
            updated[chapter_index]["opening"] = fresh[chapter_index]["opening"]
        return updated
    locked = {tuple(chapter.get("moment_ids") or []): chapter for chapter in previous if chapter.get("locked")}
    merged = []
    for chapter in fresh:
        kept = locked.get(tuple(chapter.get("moment_ids") or []))
        if kept:
            merged.append(kept)
        else:
            merged.append(chapter)
    return merged


def _dump(chapters: list[dict]) -> str:
    import json

    return json.dumps(chapters)


def _chapters_json(draft: dict) -> str:
    return _dump(draft["chapters"])


def _fact(moment: Moment, reading: MomentReading | None) -> dict:
    if reading is None:
        text = (moment.caption or "").strip() or "Nothing in this frame was identified."
        source = "none"
    else:
        text = _observation(reading)
        source = reading.source
    return {
        "moment_id": moment.id,
        "scene_index": moment.scene_index,
        "timestamp": moment.timestamp,
        "text": text or "Nothing in this frame was identified.",
        "source": source,
    }


def _observation(reading: MomentReading) -> str:
    try:
        payload = json.loads(reading.payload or "{}")
    except json.JSONDecodeError:
        payload = {}
    subject = str(payload.get("main_subject") or "").strip()
    if payload.get("prompt_version") and subject:
        parts = [subject]
        environment = str(payload.get("environment") or "").strip()
        if environment and environment.lower() not in {"not evident", "unclear", "none"} and environment.lower() not in subject.lower():
            parts.append(environment)
        objects = [str(item).strip() for item in payload.get("visible_objects") or [] if str(item).strip()]
        fresh = [item for item in objects if item.lower() not in subject.lower()]
        if fresh:
            parts.append("with " + ", ".join(fresh[:6]))
        activity = str(payload.get("visible_activity") or "").strip()
        if activity and activity.lower() not in {"not identified", "none", "unclear"}:
            parts.append(activity)
        details = [str(item).strip() for item in payload.get("distinctive_details") or [] if str(item).strip()]
        if details:
            parts.append(details[0])
        return ". ".join(part.rstrip(".") for part in parts)
    return _visible(reading.summary or reading.subject or "")


def _visible(text: str) -> str:
    cleaned = re.sub(r"^At\s+\d+:\d+\.\s*", "", (text or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _local_photo(fact: dict, facts: list[dict], index: int, style: str, length: str) -> dict:
    evidence = fact["text"].strip().rstrip(".")
    clause = _title_clause(evidence)
    subject = clause[:1].upper() + clause[1:] if clause else "An unnamed view"
    title = _usable_title(_title_from(clause), clause)
    caption = " ".join(clause.split()[:12])
    sentences = [f"{subject}."]
    rest = evidence[len(clause):].strip(" .")
    if rest:
        sentences.append(rest[:1].upper() + rest[1:] + ".")
    return {
        "moment_id": fact["moment_id"],
        "scene_index": fact["scene_index"],
        "evidence": evidence,
        "title": title,
        "caption": caption,
        "body": " ".join(sentences),
    }


def _lead(subject: str, lower: str, style: str, index: int) -> str:
    if style == "cinematic":
        return f"The shot rests on {lower}."
    if style == "documentary":
        return f"The frame records {lower}."
    if style == "travel":
        return f"No destination is named. What the photograph holds is {lower}."
    if style == "memories":
        return f"Set into the sequence is {lower}."
    if style == "nature":
        return f"Nothing here is labeled as landscape or wildlife unless the note says so. The note says: {subject}."
    openers = (
        f"{subject}.",
        f"First, the eye meets {lower}.",
        f"The photograph is given over to {lower}.",
    )
    return openers[index % len(openers)]


def _split_detail(evidence: str) -> str:
    match = re.search(r"^(.*?)\s+with\s+(.+)$", evidence, flags=re.IGNORECASE)
    if not match:
        return ""
    head = match.group(1).strip().rstrip(".")
    tail = match.group(2).strip().rstrip(".")
    head = re.sub(r"^(a|an|the)\s+", "", head, flags=re.IGNORECASE)
    if not head or not tail:
        return ""
    return f"Nothing further is named. The {head.lower()} is what holds {tail}."


def _local_book(photos: list[dict], facts: list[dict], style: str) -> dict:
    groups = _group(facts)
    chapters = []
    photo_by_id = {photo["moment_id"]: photo for photo in photos}
    for group in groups:
        titles = [photo_by_id[fact["moment_id"]]["title"] for fact in group if fact["moment_id"] in photo_by_id]
        title = titles[0] if len(titles) == 1 else _span_title(titles)
        first = photo_by_id[group[0]["moment_id"]]
        scenes = {fact["scene_index"] for fact in group}
        opening = f"{title} holds {len(group)} {'photograph' if len(group) == 1 else 'photographs'}. {first['body'].split('.')[0].rstrip('.') }."
        if len(scenes) > 1:
            opening += " The scene changes inside this passage, so the photographs share a sequence rather than one continuous action."
        chapters.append(
            {
                "title": title,
                "opening": opening,
                "moment_ids": [fact["moment_id"] for fact in group],
                "locked": False,
            }
        )
    book_title = chapters[0]["title"] if chapters else "Photographs"
    if len(chapters) == 1:
        introduction = (
            f"{book_title} is a short essay in photographs. "
            f"The selected frames stay in one passage, and the writing stays inside what those frames show. "
            f"{photos[0]['body'].split('.')[0]}."
        )
        subtitle = "One passage, told from the frames"
    else:
        names = "; ".join(chapter["title"] for chapter in chapters)
        introduction = (
            f"These photographs do not form one continuous event. "
            f"They divide, where the scene changes, into {len(chapters)} passages: {names}. "
            f"Each passage is limited to its own frames."
        )
        subtitle = "Separate scenes, in the order they appear"
    if style == "documentary":
        subtitle = "A documentary reading of the frames"
    elif style == "cinematic":
        subtitle = "A sequence of shots"
    last = photos[-1]["title"] if photos else "the last frame"
    closing = f"The essay ends on {last}. Nothing beyond the last selected frame is claimed."
    return {
        "title": book_title,
        "subtitle": subtitle,
        "introduction": introduction,
        "closing": closing,
        "chapters": chapters,
    }


def _span_title(titles: list[str]) -> str:
    if not titles:
        return "A Change of View"
    if len(titles) == 1:
        return titles[0]
    return f"From {titles[0]} to {titles[-1]}"


def _group(facts: list[dict]) -> list[list[dict]]:
    groups: list[list[dict]] = []
    current: list[dict] = []
    for fact in facts:
        if current:
            gap = fact["timestamp"] - current[-1]["timestamp"]
            if gap >= 8 or fact["scene_index"] != current[0]["scene_index"]:
                groups.append(current)
                current = []
        current.append(fact)
    if current:
        groups.append(current)
    return groups or [[]]


def _title_clause(evidence: str) -> str:
    clause = re.split(r"\.\s+", evidence, maxsplit=1)[0].strip()
    return clause or evidence


def _usable_title(title: str, evidence: str) -> str:
    cleaned = title.strip().strip("\"'")
    if not cleaned or re.fullmatch(r"(image|photo|photograph)\s*#?\d+", cleaned, flags=re.IGNORECASE) or re.fullmatch(r"\d+", cleaned):
        return _title_from(_title_clause(evidence))
    return cleaned


def _title_from(evidence: str) -> str:
    sentence = evidence.split(".")[0].strip()
    sentence = re.sub(r"^(a|an|the)\s+view\s+of\s+", "", sentence, flags=re.IGNORECASE)
    match = re.search(r"\bwith\s+(?:a|an|the)\s+(.+)$", sentence, flags=re.IGNORECASE)
    phrase = match.group(1).strip() if match and len(match.group(1).split()) >= 2 else sentence
    words = [word.strip(",;:") for word in phrase.split() if word.strip(",;:")][:6]
    if not words:
        return "An Unnamed View"
    titled = []
    for index, word in enumerate(words):
        if index and word.lower() in _SMALL:
            titled.append(word.lower())
        else:
            titled.append(word[:1].upper() + word[1:])
    title = " ".join(titled)
    if title.lower().startswith(tuple(f"{word} " for word in ("a", "an", "the"))):
        return title
    article = "An" if title[:1].lower() in "aeiou" else "A"
    return f"{article} {title}" if title else "An Unnamed View"


def build_plan(facts: list[dict]) -> str:
    """Organize the notes before any prose is written. This adds no new facts."""
    lines = [f"Photographs in order: {len(facts)}."]
    if len({fact['scene_index'] for fact in facts}) <= 1:
        lines.append("The frames stay in one scene. Do not turn them into separate events.")
    else:
        lines.append("The scene changes between some frames. Do not treat those as one continuous event.")
    counts: dict[str, int] = {}
    for fact in facts:
        for word in _words(fact["text"]):
            counts[word] = counts.get(word, 0) + 1
    recurring = [word for word, count in counts.items() if count >= 2]
    lines.append("Recurring visible words: " + (", ".join(recurring[:8]) if recurring else "none."))
    for index, fact in enumerate(facts, start=1):
        if index > 1:
            same = fact["scene_index"] == facts[index - 2]["scene_index"]
            lines.append("Same scene number. Do not comment on that." if same else "The scene number changes. Do not invent a reason.")
        lines.append(f"{index}. {fact['text']}")
        if len(fact["text"].split()) < 18 or "not identified" in fact["text"].lower():
            lines.append("This note is thin. Do not lengthen it with guesses.")
    return "\n".join(lines)


def _acceptable(parsed: dict, evidence: str) -> bool:
    body = str(parsed.get("body") or parsed.get("introduction") or "")
    blob = " ".join(str(parsed.get(key) or "") for key in ("title", "body", "introduction", "closing", "caption")).lower()
    evidence_lower = evidence.lower()
    if any(phrase in blob for phrase in _BANNED):
        return False
    if any(phrase in blob and phrase not in evidence_lower for phrase in _PAD):
        return False
    if any(phrase in blob and phrase not in evidence_lower for phrase in _FLOURISH):
        return False
    if " like a " in blob and " like a " not in evidence_lower:
        return False
    if _copies_note(body, evidence):
        return False
    evidence_words = _words(evidence)
    draft_words = _words(blob)
    if not evidence_words or not draft_words:
        return False
    overlap = evidence_words & draft_words
    needed = 1 if len(evidence_words) < 3 else 2
    if len(overlap) < needed:
        return False
    extra = draft_words - evidence_words
    if len(extra) > 3:
        return False
    if len(blob.split()) > max(90, len(evidence.split()) * 8) and len(overlap) < 3:
        return False
    return True


def _copies_note(body: str, evidence: str) -> bool:
    note = " ".join(evidence.lower().split()).strip(" .")
    prose = " ".join(body.lower().split())
    if not note or not prose:
        return False
    if prose == note:
        return True
    return prose.count(note) >= 2


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z]{4,}", text.lower()) if word not in _STOP}


def _ask_photo(db: Session, model: str, photo: dict, style: str, length: str, plan: str) -> dict | None:
    ceiling = _ceiling(photo["evidence"], length)
    prompt = (
        "You edit a photo book. Write a photograph title, a one-line caption, and a story of 2 to 4 sentences. "
        "Use only concrete nouns from the observation. Do not add objects, people, places, or actions that it does not state. "
        "Do not say the scene has not changed, that nothing further is visible, or that the picture is a collection of colors and shapes. "
        "Do not use metaphors or praise. Do not start with 'This image'. The title must name the subject, never a picture number. "
        f"Style: {STYLE_LABELS.get(style, style)}. "
        f"Write at most {ceiling} words. If the plan says the note is thin, stop well short of that.\n"
        f"{plan}\n"
        f"Observation: {photo['evidence']}\n"
        "Reply in exactly this shape:\nTITLE: a short title taken from the observation\nCAPTION: one line\nBODY: 2 to 4 sentences"
    )
    raw = _chat(db, model, prompt, min(480, ceiling * 3))
    return _parse_photo(raw) if raw else None


def _ceiling(evidence: str, length: str) -> int:
    rich = len(evidence.split()) >= 18
    if length == "concise":
        return 70
    if length == "standard":
        return 120 if rich else 80
    return 170 if rich else 90


def _ask_book(db: Session, model: str, photos: list[dict], style: str, plan: str) -> dict | None:
    notes = "\n".join(f"- {photo['title']}: {photo['evidence']}" for photo in photos)
    prompt = (
        "You are editing a photo book. Write the title, subtitle, introduction, and closing from the plan only. "
        "If the plan says the scene changes, keep those passages separate. Do not invent a trip, a date, or a person. "
        "The introduction should not repeat a photograph paragraph word for word. "
        "Do not praise the pictures or add a mood they do not state.\n"
        f"Style: {STYLE_LABELS.get(style, style)}.\n{plan}\nNotes:\n{notes}\n"
        "Reply in exactly this shape:\nTITLE: book title\nSUBTITLE: one line\nINTRODUCTION: one paragraph\nCLOSING: one short paragraph"
    )
    raw = _chat(db, model, prompt, 420)
    if not raw:
        return None
    title = _field(raw, "TITLE", "SUBTITLE")
    subtitle = _field(raw, "SUBTITLE", "INTRODUCTION")
    introduction = _field(raw, "INTRODUCTION", "CLOSING")
    closing = _field(raw, "CLOSING", None)
    if not introduction:
        return None
    return {
        "title": title.splitlines()[0][:120],
        "subtitle": subtitle.splitlines()[0][:140],
        "introduction": " ".join(introduction.split())[:1600],
        "closing": " ".join(closing.split())[:800],
    }


def _parse_photo(raw: str) -> dict | None:
    title = _field(raw, "TITLE", "CAPTION")
    caption = _field(raw, "CAPTION", "BODY")
    body = _field(raw, "BODY", None)
    if not title or not body:
        return None
    return {
        "title": title.splitlines()[0].strip(" \"'")[:120],
        "caption": caption.splitlines()[0].strip(" \"'")[:160],
        "body": " ".join(body.split())[:2000],
    }


def _field(text: str, label: str, nxt: str | None) -> str:
    if nxt:
        match = re.search(rf"{label}:\s*(.+?)(?=\n\s*{nxt}:|\Z)", text, flags=re.IGNORECASE | re.DOTALL)
    else:
        match = re.search(rf"{label}:\s*(.+)$", text, flags=re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else ""


def _chat(db: Session, model: str, prompt: str, predict: int) -> str:
    url = get_setting(db, "ollama_url").rstrip("/")
    try:
        response = httpx.post(
            f"{url}/api/chat",
            json={
                "model": model,
                "stream": False,
                "keep_alive": "10m",
                "messages": [{"role": "user", "content": prompt}],
                "options": {"temperature": 0.4, "num_predict": predict, "num_ctx": 4096},
            },
            timeout=180.0,
        )
        response.raise_for_status()
        return str((response.json().get("message") or {}).get("content") or "").strip()
    except (httpx.HTTPError, ValueError):
        return ""


def choose_writer(requested: str, configured: str, models: list[str], reachable: bool) -> tuple[str, str]:
    """Pick a local writer. Blank prefers qwen2.5:3b, then the text model. Nothing is downloaded."""
    if not reachable:
        return "", "Ollama is not reachable."
    override = os.environ.get("VIDEOALBUM_WRITER_MODEL", "").strip()
    if override:
        requested = override
    requested = requested.strip()
    if requested:
        if requested in models:
            return requested, ""
        fallback = _installed_writer(configured, models)
        if fallback:
            return fallback, f"Writer '{requested}' is not installed. Using {fallback}. Nothing was downloaded."
        return "", f"Writer '{requested}' is not installed. Nothing was downloaded."
    preferred = _installed_writer(configured, models)
    if preferred:
        return preferred, ""
    return "", "No writing model is installed."


def _installed_writer(configured: str, models: list[str]) -> str:
    for name in models:
        if name == "qwen2.5:3b" or name.startswith("qwen2.5:3b"):
            return name
    if configured and configured in models:
        return configured
    return ""


def _writer(db: Session) -> tuple[str, list[str], str]:
    reachable, models, configured, detail = ollama_status(db)
    requested = get_setting(db, "writer_model").strip()
    chosen, choice_detail = choose_writer(requested, configured, models, reachable)
    return chosen, models if reachable else [], choice_detail or detail


def _note(model: str, detail: str, accepted: int, asked: int) -> str:
    if not model:
        return "No text model is configured. The essay is arranged from the vision notes. Nothing was downloaded."
    if "not reachable" in detail.lower() or (accepted == 0 and "not reachable" in detail.lower()):
        return f"{detail} The essay is arranged from the vision notes."
    weak = "270m" in model.lower() or model.lower().endswith(":270m")
    if accepted == 0:
        requirement = ""
        if weak:
            requirement = (
                " gemma3:270m is too small for a reliable essay. A benchmark draft invented feelings the picture does not show, "
                "so drafts from it are kept only when they stay inside the notes. "
                "Install a local writer of about 3 billion parameters or more, such as Qwen2.5 3B or Llama 3.2 3B in a 4-bit build, "
                "and name it in Story writer."
            )
        return (
            f"The essay is arranged from the vision notes. {model} was asked for a draft and none of it was kept, "
            f"because it did not stay inside the observations.{requirement} Nothing was downloaded."
        )
    if accepted < asked:
        return (
            f"Written in part by {model}. {accepted} of {asked} drafts stayed inside the vision notes. "
            "The rest were arranged from those notes."
        )
    return f"Written by the local model {model} from the vision notes."


def _style(book: Storybook) -> str:
    value = getattr(book, "writing_style", "") or "essay"
    return value if value in STYLES else "essay"


def _length(book: Storybook) -> str:
    value = getattr(book, "writing_length", "") or "detailed"
    return value if value in LENGTHS else "detailed"


def _readings(db: Session, moments: list[Moment]) -> dict[int, MomentReading]:
    ids = [moment.id for moment in moments]
    if not ids:
        return {}
    rows = db.scalars(select(MomentReading).where(MomentReading.moment_id.in_(ids))).all()
    return {row.moment_id: row for row in rows}


def _latest(db: Session, storybook_id: int) -> StoryNarrative | None:
    return db.scalars(
        select(StoryNarrative).where(StoryNarrative.storybook_id == storybook_id).order_by(StoryNarrative.id.desc())
    ).first()
