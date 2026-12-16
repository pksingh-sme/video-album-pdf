"""Four editorial PDF templates. Photographs keep their aspect ratio."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image as PILImage
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.services.analyze import contain

PALETTES = {
    "cinematic": {"bg": (0.078, 0.063, 0.055), "text": (0.953, 0.918, 0.875), "muted": (0.72, 0.67, 0.61), "accent": (0.878, 0.643, 0.353)},
    "travel": {"bg": (0.953, 0.925, 0.875), "text": (0.165, 0.129, 0.094), "muted": (0.427, 0.361, 0.302), "accent": (0.545, 0.353, 0.196)},
    "minimal": {"bg": (1, 1, 1), "text": (0.12, 0.12, 0.12), "muted": (0.45, 0.45, 0.45), "accent": (0.15, 0.15, 0.15)},
    "contact": {"bg": (0.969, 0.969, 0.961), "text": (0.12, 0.12, 0.12), "muted": (0.4, 0.4, 0.4), "accent": (0.2, 0.2, 0.2)},
}

_FONTS_READY = False


@dataclass
class PdfMoment:
    image_path: str
    width: int
    height: int
    timestamp: float
    caption: str
    scene_index: int
    scene_change: bool
    is_cover: bool
    chapter: str = ""
    essay_title: str = ""
    essay_body: str = ""
    moment_id: int = 0


@dataclass
class PdfSpec:
    title: str
    description: str
    template: str
    page_size: str
    quality: str
    video_title: str
    filename: str
    duration: float
    resolution: str
    taken_label: str
    moments: list[PdfMoment]
    subtitle: str = ""
    closing: str = ""
    chapters: list | None = None


def render_story_pdf(spec: PdfSpec, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    _register_fonts()
    pagesize = landscape(A4) if spec.page_size == "a4-landscape" else A4
    pdf = canvas.Canvas(str(dest), pagesize=pagesize)
    pdf.setTitle(spec.title or spec.video_title)
    pdf.setAuthor("Video Album")
    palette = PALETTES.get(spec.template, PALETTES["cinematic"])
    cover = next((moment for moment in spec.moments if moment.is_cover), None)
    if cover is None and spec.moments:
        cover = spec.moments[0]
    pages = 0

    def finish() -> None:
        nonlocal pages
        pdf.showPage()
        pages += 1

    _cover(pdf, pagesize, palette, spec, cover)
    finish()
    _intro(pdf, pagesize, palette, spec)
    finish()
    body = list(spec.moments)
    if spec.template == "contact":
        chunks = [body[index : index + 6] for index in range(0, len(body), 6)] or [[]]
        for chunk in chunks:
            if not chunk:
                continue
            _contact(pdf, pagesize, palette, spec, chunk)
            finish()
    else:
        opened: set[int] = set()
        for moment in body:
            chapter_index = _chapter_index(spec, moment)
            chapter = _chapter(spec, chapter_index)
            if chapter and (chapter.get("opening") or "").strip() and chapter_index not in opened:
                _chapter_page(pdf, pagesize, palette, spec, chapter)
                finish()
                opened.add(chapter_index)
            leftover = _feature(pdf, pagesize, palette, spec, moment)
            finish()
            while leftover:
                leftover = _continuation(pdf, pagesize, palette, spec, moment, leftover)
                finish()
    _close(pdf, pagesize, palette, spec, len(spec.moments))
    finish()
    pdf.save()
    return pages


def _register_fonts() -> None:
    global _FONTS_READY
    if _FONTS_READY:
        return
    fonts = Path(r"C:\Windows\Fonts")
    mapping = {
        "StorySerif": fonts / "georgia.ttf",
        "StorySerif-Bold": fonts / "georgiab.ttf",
        "StorySans": fonts / "segoeui.ttf",
        "StorySans-Bold": fonts / "segoeuib.ttf",
    }
    for name, path in mapping.items():
        if path.is_file() and name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(path)))
    _FONTS_READY = True


def _font(preferred: str, fallback: str) -> str:
    if preferred in pdfmetrics.getRegisteredFontNames():
        return preferred
    return fallback


def _fill(pdf: canvas.Canvas, pagesize, rgb) -> None:
    pdf.setFillColorRGB(*rgb)
    pdf.rect(0, 0, pagesize[0], pagesize[1], stroke=0, fill=1)


def _image(pdf: canvas.Canvas, moment: PdfMoment, box, quality: str) -> None:
    x, y, box_w, box_h = box
    reader, img_w, img_h = _reader(moment, quality)
    draw_w, draw_h = contain(box_w, box_h, img_w, img_h)
    if draw_w <= 1 or draw_h <= 1:
        return
    left = x + (box_w - draw_w) / 2
    bottom = y + (box_h - draw_h) / 2
    pdf.drawImage(reader, left, bottom, draw_w, draw_h, mask="auto")


def _reader(moment: PdfMoment, quality: str) -> tuple[ImageReader, int, int]:
    image = PILImage.open(moment.image_path).convert("RGB")
    limit = 1200 if quality == "screen" else 2000
    image.thumbnail((limit, limit))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=72 if quality == "screen" else 88, optimize=True)
    buffer.seek(0)
    return ImageReader(buffer), image.width, image.height


def _wrap(text: str, font: str, size: float, width: float, limit: int = 6) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(trial, font, size) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines[:limit]


def _stamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def _caption(moment: PdfMoment) -> str:
    if moment.caption.strip():
        return moment.caption.strip()
    kind = "Scene change" if moment.scene_change else "Representative frame"
    return f"{kind} · {_stamp(moment.timestamp)}"


def _cover(pdf, pagesize, palette, spec: PdfSpec, cover: PdfMoment | None) -> None:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    if cover is not None:
        _image(pdf, cover, (36, height * 0.34, width - 72, height * 0.58), spec.quality)
    serif = _font("StorySerif", "Times-Bold")
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["accent"])
    pdf.setFont(sans, 9)
    pdf.drawString(40, height - 32, "VIDEO STORY")
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(serif, 28)
    title_lines = _wrap(spec.title or spec.video_title, serif, 28, width - 80, 2)
    y = 78 + 18 * max(0, len(title_lines) - 1)
    for line in title_lines:
        pdf.drawString(40, y, line)
        y -= 32
    pdf.setFillColorRGB(*palette["muted"])
    pdf.setFont(sans, 11)
    blurb = (spec.subtitle or "").strip() or _first_sentence(spec.description)
    for line in _wrap(blurb, sans, 11, width - 80, 2):
        pdf.drawString(40, 46, line)
        break


def _intro(pdf, pagesize, palette, spec: PdfSpec) -> None:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    serif = _font("StorySerif", "Times-Bold")
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(serif, 22)
    pdf.drawString(48, height - 72, "Introduction")
    pdf.setStrokeColorRGB(*palette["accent"])
    pdf.setLineWidth(0.6)
    pdf.line(48, height - 84, 168, height - 84)
    pdf.setFillColorRGB(*palette["text"])
    note = spec.description.strip() or "These photographs are the selected frames, in the order they appear."
    y = height - 120
    for line in _wrap(note, sans, 12, width - 96, 28):
        pdf.drawString(48, y, line)
        y -= 18
        if y < 48:
            break
    _footer(pdf, pagesize, palette, "Introduction")


def _feature(pdf, pagesize, palette, spec: PdfSpec, moment: PdfMoment) -> str:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    margin = 64 if spec.template == "minimal" else 40
    serif = _font("StorySerif", "Times-Roman")
    sans = _font("StorySans", "Helvetica")
    body = (moment.essay_body or "").strip()
    if not body:
        if moment.chapter:
            pdf.setFillColorRGB(*palette["accent"])
            pdf.setFont(sans, 9)
            pdf.drawString(margin, height - 28, moment.chapter[:90])
        caption_h = 78
        _image(pdf, moment, (margin, caption_h, width - margin * 2, height - caption_h - margin), spec.quality)
        pdf.setFillColorRGB(*palette["text"])
        pdf.setFont(serif, 12)
        y = 48
        for line in _wrap(_caption(moment), serif, 12, width - margin * 2, 2):
            pdf.drawString(margin, y, line)
            y -= 15
        _footer(pdf, pagesize, palette, spec.title)
        return ""
    title = (moment.essay_title or _caption(moment)).strip()
    pdf.setFillColorRGB(*palette["accent"])
    pdf.setFont(sans, 9)
    pdf.drawString(margin, height - 28, (moment.chapter or title)[:90])
    text_top = 168
    _image(pdf, moment, (margin, text_top, width - margin * 2, height - text_top - 40), spec.quality)
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(_font("StorySerif-Bold", "Times-Bold"), 13)
    y = text_top - 22
    for line in _wrap(title, _font("StorySerif-Bold", "Times-Bold"), 13, width - margin * 2, 2):
        pdf.drawString(margin, y, line)
        y -= 16
    pdf.setFillColorRGB(*palette["muted"])
    pdf.setFont(sans, 9)
    for line in _wrap(_caption(moment), sans, 9, width - margin * 2, 2):
        pdf.drawString(margin, y, line)
        y -= 12
    y -= 6
    pdf.setFillColorRGB(*palette["text"])
    leftover = _draw_words(pdf, body, serif, 10.5, width - margin * 2, margin, y, 36, 14)
    _footer(pdf, pagesize, palette, spec.title)
    return leftover


def _contact(pdf, pagesize, palette, spec: PdfSpec, moments: list[PdfMoment]) -> None:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(_font("StorySerif", "Times-Bold"), 16)
    pdf.drawString(28, height - 36, spec.title or "Contact sheet")
    cols = 3 if width > height else 2
    rows = 2 if width > height else 3
    left, bottom, right, top = 28, 36, width - 28, height - 52
    cell_w = (right - left) / cols
    cell_h = (top - bottom) / rows
    for index, moment in enumerate(moments[: cols * rows]):
        col = index % cols
        row = index // cols
        x = left + col * cell_w
        y = top - (row + 1) * cell_h
        _image(pdf, moment, (x + 6, y + 28, cell_w - 12, cell_h - 40), spec.quality)
        pdf.setFillColorRGB(*palette["muted"])
        pdf.setFont(sans, 7)
        label = (moment.essay_title or _caption(moment)).strip()
        pdf.drawString(x + 6, y + 14, label[:46])
        pdf.setFillColorRGB(*palette["text"])
        pdf.drawString(x + 6, y + 4, _caption(moment)[:46])
    _footer(pdf, pagesize, palette, "Contact sheet")


def _close(pdf, pagesize, palette, spec: PdfSpec, count: int) -> None:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    serif = _font("StorySerif", "Times-Bold")
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(serif, 26)
    pdf.drawString(48, height - 84, "Closing")
    reflection = (spec.closing or "").strip() or "The photographs end here."
    pdf.setFont(sans, 12)
    y = height - 130
    for line in _wrap(reflection, sans, 12, width - 96, 16):
        pdf.drawString(48, y, line)
        y -= 18
    pdf.setFillColorRGB(*palette["muted"])
    pdf.setFont(sans, 9)
    pdf.drawString(48, 48, f"{count} photographs. Made locally. The original video was not changed.")


def _chapter_index(spec: PdfSpec, moment: PdfMoment) -> int:
    for index, chapter in enumerate(spec.chapters or []):
        if not isinstance(chapter, dict):
            continue
        if moment.moment_id in {int(item) for item in chapter.get("moment_ids") or []}:
            return index
    return -1


def _chapter(spec: PdfSpec, index: int) -> dict | None:
    chapters = spec.chapters or []
    if index < 0 or index >= len(chapters) or not isinstance(chapters[index], dict):
        return None
    return chapters[index]


def _chapter_page(pdf, pagesize, palette, spec: PdfSpec, chapter: dict) -> None:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    serif = _font("StorySerif", "Times-Bold")
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["accent"])
    pdf.setFont(sans, 9)
    pdf.drawString(48, height - 72, "CHAPTER")
    pdf.setFillColorRGB(*palette["text"])
    pdf.setFont(serif, 26)
    y = height - 120
    for line in _wrap(str(chapter.get("title") or "Passage"), serif, 26, width - 96, 3):
        pdf.drawString(48, y, line)
        y -= 32
    pdf.setFont(sans, 12)
    y -= 8
    for line in _wrap(str(chapter.get("opening") or ""), sans, 12, width - 96, 18):
        pdf.drawString(48, y, line)
        y -= 18
    _footer(pdf, pagesize, palette, spec.title)


def _continuation(pdf, pagesize, palette, spec: PdfSpec, moment: PdfMoment, text: str) -> str:
    width, height = pagesize
    _fill(pdf, pagesize, palette["bg"])
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["muted"])
    pdf.setFont(sans, 9)
    pdf.drawString(48, height - 48, (moment.essay_title or spec.title)[:80])
    leftover = _draw_words(pdf, text, _font("StorySerif", "Times-Roman"), 11, width - 96, 48, height - 78, 40, 16)
    _footer(pdf, pagesize, palette, spec.title)
    return leftover


def _draw_words(pdf, text: str, font: str, size: float, width: float, x: float, y: float, bottom: float, leading: float) -> str:
    words = (text or "").split()
    if not words:
        return ""
    pdf.setFont(font, size)
    line = ""
    index = 0
    while index < len(words):
        trial = f"{line} {words[index]}".strip()
        if pdfmetrics.stringWidth(trial, font, size) <= width:
            line = trial
            index += 1
            continue
        if y < bottom:
            pending = ([line] if line else []) + words[index:]
            return " ".join(pending)
        if not line:
            pdf.drawString(x, y, words[index])
            index += 1
        else:
            pdf.drawString(x, y, line)
            line = ""
        y -= leading
    if line:
        if y < bottom:
            return line
        pdf.drawString(x, y, line)
    return ""


def _first_sentence(text: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return "A sequence of photographs."
    return cleaned.split(".")[0][:140]


def _footer(pdf, pagesize, palette, label: str) -> None:
    sans = _font("StorySans", "Helvetica")
    pdf.setFillColorRGB(*palette["muted"])
    pdf.setFont(sans, 8)
    pdf.drawString(28, 16, label)
    pdf.drawRightString(pagesize[0] - 28, 16, str(pdf.getPageNumber()))
