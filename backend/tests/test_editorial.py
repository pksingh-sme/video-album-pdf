"""Editorial writing stays inside the vision notes and does not copy locked text."""

from __future__ import annotations

import io
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pypdf import PdfReader

from app.main import app
from app.services.media import tool_path
from app.services.story_ai import _trim_loop, generic_only, parse_observation, reading_is_current, VISION_PROMPT_VERSION
from app.services.story_writer import (
    _acceptable,
    _apply,
    _local_book,
    _local_photo,
    _title_from,
    _usable_title,
    apply_book_details,
    approve_book_details,
    build_plan,
    choose_writer,
    suggest_book_fields,
)

FFMPEG = tool_path("ffmpeg")


def test_photograph_notes_reject_shape_lists_and_stale_readings():
    sample = (
        "Subject: Residential street beside a lake\n"
        "Setting: Suburban neighbourhood\n"
        "Objects: houses, road, trees, mountains\n"
        "Action: none\n"
        "Detail: flowering shrubs\n"
        "Unclear: none"
    )
    parsed = parse_observation(sample)
    assert "street" in parsed["main_subject"].lower()
    assert "houses" in parsed["visible_objects"]
    assert "flowering shrubs" in parsed["distinctive_details"]
    looped = "urn, tree, house, fence, car, " + ", ".join(["tree", "house"] * 20)
    assert _trim_loop(looped) == "urn, tree, house, fence, car"
    assert generic_only("urns, circles, and rectangles")
    assert generic_only("A red circle on a green field") is False
    assert _usable_title("Image 181", "A residential street beside a lake") != "Image 181"
    stale = {"mtime_ns": 5, "prompt_version": "colors"}
    assert reading_is_current(stale, "moondream:latest", "vision", 5, "moondream:latest") is False
    current = {"mtime_ns": 5, "prompt_version": VISION_PROMPT_VERSION}
    assert reading_is_current(current, "moondream:latest", "vision", 5, "moondream:latest") is True
    padded = {"title": "A Street", "body": "The scene has not changed. Houses stand along the road."}
    assert _acceptable(padded, "Houses stand along the road") is False


def test_titles_come_from_the_observation_and_bad_drafts_are_refused():
    evidence = "A television screen with a rainbow of colors"
    title = _title_from(evidence)
    assert "Chapter" not in title
    assert "rainbow" in title.lower() or "color" in title.lower()
    fact = {"moment_id": 1, "scene_index": 0, "timestamp": 1, "text": evidence, "source": "vision"}
    other = {"moment_id": 2, "scene_index": 1, "timestamp": 12, "text": "A blue door in a white wall", "source": "vision"}
    photos = [
        _local_photo(fact, [fact, other], 0, "essay", "detailed"),
        _local_photo(other, [fact, other], 1, "essay", "detailed"),
    ]
    book = _local_book(photos, [fact, other], "essay")
    assert len(book["chapters"]) == 2
    assert all(not chapter["title"].startswith("Chapter") for chapter in book["chapters"])
    blob = " ".join(photo["body"] for photo in photos).lower()
    assert "this image" not in blob
    assert "fragility" not in blob
    assert "television" in blob or "rainbow" in blob
    assert "door" in blob
    invented = {
        "title": "The Fragility of Life",
        "caption": "A poignant reminder",
        "body": "This image evokes a sense of wonder and the fragility of life.",
    }
    assert _acceptable(invented, evidence) is False
    grounded = {
        "title": "A Rainbow of Colors",
        "caption": "Rainbow of colors",
        "body": "A television screen holds a rainbow of colors.",
    }
    assert _acceptable(grounded, evidence) is True


def test_qwen_is_preferred_and_the_plan_does_not_add_facts():
    import os

    previous = os.environ.pop("VIDEOALBUM_WRITER_MODEL", None)
    try:
        preferred, _detail = choose_writer("", "gemma3:270m", ["gemma3:270m", "qwen2.5:3b", "moondream:latest"], True)
        assert preferred == "qwen2.5:3b"
        fallback, note = choose_writer("missing:7b", "gemma3:270m", ["gemma3:270m", "qwen2.5:3b"], True)
        assert fallback == "qwen2.5:3b"
        assert "not installed" in note.lower()
        assert "downloaded" in note.lower()
        only_gemma, _detail = choose_writer("", "gemma3:270m", ["gemma3:270m"], True)
        assert only_gemma == "gemma3:270m"
    finally:
        if previous is not None:
            os.environ["VIDEOALBUM_WRITER_MODEL"] = previous
    evidence = "A television screen with a rainbow of colors"
    facts = [
        {"moment_id": 1, "scene_index": 0, "timestamp": 1, "text": evidence, "source": "vision"},
        {"moment_id": 2, "scene_index": 1, "timestamp": 12, "text": "A blue door in a white wall", "source": "vision"},
    ]
    plan = build_plan(facts).lower()
    assert "scene changes" in plan
    assert "thin" in plan
    assert "door" in plan
    assert "person" not in plan
    repeated = {"title": "A Rainbow of Colors", "body": f"{evidence}. {evidence}."}
    assert _acceptable(repeated, evidence) is False
    florid = {
        "title": "Colorful Canvas",
        "body": "A television screen unfolds like a vibrant canvas, its colors dance and shimmer.",
    }
    assert _acceptable(florid, evidence) is False


def test_book_details_keep_locked_text_and_refuse_mood(monkeypatch):
    monkeypatch.setattr("app.services.story_writer._writer", lambda _db: ("qwen2.5:3b", ["qwen2.5:3b"], ""))
    monkeypatch.setattr(
        "app.services.story_writer._ask_book",
        lambda *_args, **_kwargs: {
            "title": "Mesmerizing Rainbow",
            "subtitle": "A vibrant canvas",
            "introduction": "The colors dance and shimmer in harmony.",
            "closing": "Beauty unfolds.",
        },
    )
    evidence = "A television screen with a rainbow of colors"
    facts = [{"moment_id": 1, "scene_index": 0, "timestamp": 1, "text": evidence, "source": "vision"}]
    suggestion = suggest_book_fields(None, facts, "essay")
    blob = " ".join(suggestion[key] for key in ("title", "subtitle", "introduction", "closing")).lower()
    assert "mesmer" not in blob
    assert "vibrant" not in blob
    assert "beauty" not in blob
    assert "rainbow" in blob or "color" in blob
    assert "person" not in suggestion["plan"].lower()
    book = SimpleNamespace(
        title="Working title",
        title_locked=True,
        subtitle="",
        subtitle_locked=False,
        description="",
        intro_locked=False,
        closing="Keep the close",
        closing_locked=True,
        details_state="",
        details_note="",
        updated_at=None,
    )
    written = apply_book_details(book, suggestion)
    assert book.title == "Working title"
    assert book.closing == "Keep the close"
    assert "subtitle" in written
    assert "introduction" in written
    assert book.details_state == "review"
    approve_book_details(book)
    assert book.details_state == "approved"
    assert book.title_locked and book.subtitle_locked and book.intro_locked and book.closing_locked
    again = apply_book_details(book, suggestion)
    assert again == []
    assert book.subtitle_locked
    book.subtitle_locked = False
    book.subtitle = "Keep the subtitle"
    one = apply_book_details(book, suggestion, {"title"})
    assert one == []
    assert book.subtitle == "Keep the subtitle"
    book.title_locked = False
    replaced = apply_book_details(book, suggestion, {"subtitle"})
    assert replaced == ["subtitle"]
    assert book.title == "Working title"


def test_locked_text_is_not_replaced():
    moment = SimpleNamespace(
        id=7,
        title_locked=True,
        story_locked=True,
        caption_locked=True,
        caption="Keep this",
        essay_title="My title",
        essay_body="My paragraph",
    )
    book = SimpleNamespace(
        title="Pattern study",
        title_locked=False,
        subtitle="",
        subtitle_locked=False,
        description="Hello",
        intro_locked=True,
        closing="",
        closing_locked=False,
    )
    draft = {
        "title": "A Rainbow of Colors",
        "subtitle": "One passage",
        "introduction": "A new introduction that must not replace a locked one.",
        "closing": "Ends here.",
        "photos": [{"moment_id": 7, "title": "Replacement", "caption": "Replacement caption", "body": "Replacement body"}],
    }
    _apply(book, [moment], draft, set(), scope="all")
    assert moment.essay_title == "My title"
    assert moment.essay_body == "My paragraph"
    assert moment.caption == "Keep this"
    moment.story_locked = False
    _apply(book, [moment], draft, set(), scope="all")
    assert moment.essay_title == "My title"
    assert moment.essay_body == "Replacement body"
    moment.title_locked = False
    moment.story_locked = True
    moment.essay_body = "My paragraph"
    _apply(book, [moment], draft, set(), scope="all")
    assert moment.essay_title == "Replacement"
    assert moment.essay_body == "My paragraph"
    assert book.description == "Hello"
    assert book.closing == "Ends here."


def test_details_route_uses_saved_notes_and_does_not_read_pictures(monkeypatch, tmp_path: Path):
    def _refuse_vision(*_args, **_kwargs):
        raise AssertionError("Book details tried to read a picture.")

    monkeypatch.setattr("app.services.story_ai._read_moment", _refuse_vision)
    monkeypatch.setattr("app.services.story_writer._writer", lambda _db: ("qwen2.5:3b", ["qwen2.5:3b"], ""))
    monkeypatch.setattr(
        "app.services.story_writer._ask_book",
        lambda *_args, **_kwargs: {
            "title": "A Rainbow of Colors",
            "subtitle": "One passage from the frames",
            "introduction": "A television screen holds a rainbow of colors.",
            "closing": "The passage ends on the television screen.",
        },
    )
    from app.database import SessionLocal
    from app.models import Moment, MomentReading, Storybook, Video, utcnow

    with TestClient(app) as client:
        db = SessionLocal()
        video = Video(path=str(tmp_path / "clip.mp4"), filename="clip.mp4", title="Clip", imported_at=utcnow())
        db.add(video)
        db.commit()
        book = Storybook(video_id=video.id, title="Working title", status="ready", created_at=utcnow(), updated_at=utcnow())
        db.add(book)
        db.commit()
        moment = Moment(
            storybook_id=book.id,
            timestamp=1,
            selected=True,
            caption="Color bars",
            caption_locked=True,
            image_path="",
            position=0,
        )
        db.add(moment)
        db.commit()
        db.add(
            MomentReading(
                moment_id=moment.id,
                source="vision",
                model="moondream:latest",
                subject="A television screen",
                summary="At 0:01. A television screen with a rainbow of colors",
                confidence="reported",
                payload="{}",
                created_at=utcnow(),
            )
        )
        db.commit()
        book_id = book.id
        db.close()
        started = client.post(f"/api/storybooks/{book_id}/details", json={"read_if_missing": False})
        assert started.status_code == 200, started.text
        done = _wait(client, started.json()["id"], 20)
        assert done["status"] == "done", done
        ready = client.get(f"/api/storybooks/{book_id}").json()
        assert ready["details_state"] == "review"
        assert "rainbow" in ready["title"].lower() or "color" in ready["title"].lower()
        assert ready["narrative"] is None
        assert ready["moments"][0]["caption"] == "Color bars"
        assert ready["moments"][0]["caption_locked"] is True
        approved = client.post(f"/api/storybooks/{book_id}/details/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["details_state"] == "approved"
        assert approved.json()["title_locked"] is True
        assert approved.json()["closing_locked"] is True


def test_shapes_become_an_essay_not_a_caption_list(tmp_path: Path):
    try:
        tags = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3).json()
        names = [item.get("name") for item in tags.get("models") or []]
    except httpx.HTTPError:
        names = []
    assert "moondream:latest" in names
    source = _shapes(tmp_path)
    with TestClient(app) as client:
        client.put("/api/settings", json={"vision_model": "moondream:latest"})
        try:
            _shapes_story(client, source)
        finally:
            client.put("/api/settings", json={"vision_model": ""})


def _shapes_story(client: TestClient, source: Path) -> None:
    imported = client.post("/api/import", json={"path": str(source.parent)})
    assert imported.status_code == 200
    assert _wait(client, imported.json()["id"], 90)["status"] == "done"
    video = next(item for item in client.get("/api/videos").json()["items"] if item["filename"] == source.name)
    created = client.post(
        "/api/storybooks",
        json={"video_id": video["id"], "title": "Three shapes", "profile": "quick", "highlight_count": 6},
    )
    book_id = created.json()["id"]
    assert _wait(client, client.post(f"/api/storybooks/{book_id}/analyze").json()["id"], 90)["status"] == "done"
    story = client.get(f"/api/storybooks/{book_id}").json()
    selected = [moment for moment in story["moments"] if moment["selected"]]
    assert len(selected) >= 2
    locked = client.patch(f"/api/moments/{selected[0]['id']}", json={"caption": "Keep this caption"})
    assert locked.json()["moments"]
    told = _wait(client, client.post(f"/api/storybooks/{book_id}/narrate").json()["id"], 240)
    assert told["status"] == "done", told
    ready = client.get(f"/api/storybooks/{book_id}").json()
    assert ready["narrative"]["source"] == "editorial"
    assert ready["writing_style"] == "essay"
    assert ready["writing_length"] == "detailed"
    titles = [chapter["title"] for chapter in ready["narrative"]["chapters"]]
    assert titles
    assert all(not title.startswith("Chapter ") for title in titles)
    kept = next(moment for moment in ready["moments"] if moment["id"] == selected[0]["id"])
    assert kept["caption"] == "Keep this caption"
    assert kept["essay_body"]
    assert "this image" not in kept["essay_body"].lower()
    assert "fragility" not in ready["narrative"]["text"].lower()
    rendered = client.post(f"/api/storybooks/{book_id}/render")
    assert rendered.status_code == 200, rendered.text
    pdf = client.get(rendered.json()["file_url"])
    words = "\n".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Introduction" in words
    assert "Closing" in words
    assert any(title.split()[0] in words for title in titles)
    assert "Length" not in words
    assert "Picture" not in words


def _shapes(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    drawings = [
        ((40, 120, 70), (210, 40, 40), "ellipse"),
        ((180, 180, 180), (40, 70, 160), "rectangle"),
        ((150, 200, 230), (230, 180, 40), "ellipse"),
    ]
    frame = 0
    for paper, ink, kind in drawings:
        image = Image.new("RGB", (640, 360), paper)
        draw = ImageDraw.Draw(image)
        if kind == "ellipse":
            draw.ellipse((220, 80, 420, 280), fill=ink)
        else:
            draw.rectangle((160, 70, 480, 290), fill=ink)
        for _copy in range(3):
            image.save(folder / f"frame{frame}.jpg", quality=90)
            frame += 1
    dest = folder / "three-shapes.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-framerate", "1", "-i", str(folder / "frame%d.jpg"), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "15", str(dest)],
        check=True,
        timeout=40,
    )
    return dest


def _wait(client: TestClient, job_id: str, seconds: int) -> dict:
    deadline = time.time() + seconds
    last: dict = {}
    while time.time() < deadline:
        last = client.get(f"/api/jobs/{job_id}").json()
        if last["status"] in {"done", "error", "cancelled"}:
            return last
        time.sleep(0.4)
    raise AssertionError(f"job did not finish: {last}")
