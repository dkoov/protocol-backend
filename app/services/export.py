"""Протокол встречи одним файлом: Word (.docx) или PDF.

Содержимое одно и то же — сначала собираем «модель документа» (`Protocol`), потом печатаем её
в нужный формат. Так Word и PDF не расходятся, а тесты проверяют сборку один раз.
"""

import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.models import Meeting, Task

FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
DEFAULT_TZ = "Europe/Moscow"

MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]


@dataclass
class Replica:
    speaker: str
    timecode: str
    text: str


@dataclass
class Protocol:
    title: str
    subtitle: str  # дата, время и длительность
    participants: list[str]
    overview: str | None
    decisions: list[str]
    topics: list[tuple[str, str]]
    tasks: list[str]
    transcript: list[Replica] = field(default_factory=list)


def _zone(tz: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _duration(sec: int) -> str:
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} ч {m} мин"
    return f"{m} мин {s} с" if m else f"{s} с"


def _timecode(ms: int) -> str:
    total = ms // 1000
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _task_line(task: Task) -> str:
    parts = [task.title]
    extra = []
    if task.assignee:
        extra.append(task.assignee)
    if task.due_date:
        extra.append(f"до {task.due_date.day} {MONTHS[task.due_date.month - 1]}")
    if extra:
        parts.append(" — " + ", ".join(extra))
    if task.is_done:
        parts.append(" (выполнено)")
    return "".join(parts)


def build_protocol(meeting: Meeting, tasks: list[Task], *, tz: str | None, with_transcript: bool) -> Protocol:
    started: datetime = meeting.started_at.astimezone(_zone(tz))
    subtitle = (
        f"{started.day} {MONTHS[started.month - 1]} {started.year}, {started:%H:%M} · "
        f"{_duration(meeting.duration_sec)}"
    )
    names = {s.id: s.name for s in meeting.speakers}
    transcript: list[Replica] = []
    if with_transcript:
        # Подряд идущие реплики одного человека склеиваем в один абзац — так читать легче.
        for seg in sorted(meeting.segments, key=lambda s: s.start_ms):
            name = names.get(seg.speaker_id, seg.speaker_id)
            if transcript and transcript[-1].speaker == name:
                transcript[-1].text += " " + seg.text.strip()
            else:
                transcript.append(Replica(name, _timecode(seg.start_ms), seg.text.strip()))
    return Protocol(
        title=meeting.title,
        subtitle=subtitle,
        participants=[s.name for s in meeting.speakers],
        overview=meeting.summary_overview,
        decisions=list(meeting.summary_decisions or []),
        topics=[(t.get("title", ""), t.get("summary", "")) for t in meeting.summary_topics or []],
        tasks=[_task_line(t) for t in sorted(tasks, key=lambda t: (t.is_done, t.created_at))],
        transcript=transcript,
    )


def file_name(title: str, ext: str) -> str:
    """Имя файла из названия встречи: без символов, которые не любят файловые системы."""
    safe = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", title).strip()[:80] or "Протокол"
    return f"{safe}.{ext}"


# ---------------------------------------------------------------- Word


def to_docx(p: Protocol) -> bytes:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    grey = RGBColor(0x6B, 0x72, 0x80)

    doc.add_heading(p.title, level=0)
    sub = doc.add_paragraph(p.subtitle)
    sub.runs[0].font.color.rgb = grey
    if p.participants:
        para = doc.add_paragraph()
        para.add_run("Участники: ").bold = True
        para.add_run(", ".join(p.participants))

    if p.overview:
        doc.add_heading("Кратко", level=1)
        doc.add_paragraph(p.overview)
    if p.decisions:
        doc.add_heading("Решения", level=1)
        for d in p.decisions:
            doc.add_paragraph(d, style="List Bullet")
    if p.tasks:
        doc.add_heading("Задачи", level=1)
        for t in p.tasks:
            doc.add_paragraph(t, style="List Bullet")
    if p.topics:
        doc.add_heading("Ход обсуждения", level=1)
        for i, (title, summary) in enumerate(p.topics, 1):
            para = doc.add_paragraph()
            para.add_run(f"{i}. {title}").bold = True
            if summary:
                doc.add_paragraph(summary)
    if p.transcript:
        doc.add_heading("Расшифровка", level=1)
        for r in p.transcript:
            para = doc.add_paragraph()
            head = para.add_run(f"{r.speaker}  ")
            head.bold = True
            code = para.add_run(r.timecode)
            code.font.color.rgb = grey
            code.font.size = Pt(9)
            doc.add_paragraph(r.text)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- PDF


def to_pdf(p: Protocol) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(format="A4")
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(auto=True, margin=18)
    # Встроенные шрифты PDF не знают кириллицу — подключаем DejaVu из assets/fonts.
    pdf.add_font("DejaVu", "", str(FONTS_DIR / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS_DIR / "DejaVuSans-Bold.ttf"))
    pdf.set_title(p.title)
    pdf.set_creator("Протокол")
    pdf.add_page()
    width = pdf.epw
    nl = {"new_x": XPos.LMARGIN, "new_y": YPos.NEXT}

    def text(s: str, size: float = 11, bold: bool = False, color: int = 0x1F2937, h: float = 5.6) -> None:
        pdf.set_font("DejaVu", "B" if bold else "", size)
        pdf.set_text_color(color >> 16, (color >> 8) & 0xFF, color & 0xFF)
        pdf.multi_cell(width, h, s, align="L", **nl)

    def heading(s: str) -> None:
        pdf.ln(4)
        text(s, size=14, bold=True, color=0x3B5BDB, h=8)
        pdf.ln(1)

    def bullets(items: list[str]) -> None:
        for item in items:
            text(f"•  {item}")
            pdf.ln(1)

    text(p.title, size=20, bold=True, h=10)
    text(p.subtitle, size=10, color=0x6B7280)
    if p.participants:
        pdf.ln(2)
        text("Участники: " + ", ".join(p.participants), size=10)

    if p.overview:
        heading("Кратко")
        text(p.overview)
    if p.decisions:
        heading("Решения")
        bullets(p.decisions)
    if p.tasks:
        heading("Задачи")
        bullets(p.tasks)
    if p.topics:
        heading("Ход обсуждения")
        for i, (title, summary) in enumerate(p.topics, 1):
            text(f"{i}. {title}", bold=True)
            if summary:
                text(summary)
            pdf.ln(2)
    if p.transcript:
        heading("Расшифровка")
        for r in p.transcript:
            text(f"{r.speaker}   {r.timecode}", size=10, bold=True, color=0x374151)
            text(r.text, size=10.5)
            pdf.ln(2)

    return bytes(pdf.output())
