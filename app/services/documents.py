"""Документы к встрече: извлечение текста и подсказки для нейросети."""

import io
import re
import uuid
from collections import Counter
from typing import BinaryIO

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError, not_found
from app.models import Meeting, MeetingDocument

MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_DOCUMENTS_PER_MEETING = 10
MAX_TEXT_CHARS = 200_000  # примерно 80 страниц; длиннее — обрезаем

SUPPORTED = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".txt": "text",
    ".md": "text",
}


def _kind(filename: str, content_type: str | None) -> str | None:
    lower = filename.lower()
    for ext, kind in SUPPORTED.items():
        if lower.endswith(ext):
            return kind
    ct = (content_type or "").split(";")[0].strip().lower()
    return {
        "application/pdf": "pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "text/plain": "text",
        "text/markdown": "text",
    }.get(ct)


def extract_text(data: bytes, kind: str) -> str:
    if kind == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    elif kind == "docx":
        import docx

        document = docx.Document(io.BytesIO(data))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        text = "\n".join(parts)
    else:
        for encoding in ("utf-8-sig", "cp1251"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = data.decode("utf-8", errors="ignore")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:MAX_TEXT_CHARS]


def add_document(
    db: Session, meeting: Meeting, *, filename: str, content_type: str | None, stream: BinaryIO
) -> MeetingDocument:
    count = db.scalar(select(func.count()).where(MeetingDocument.meeting_id == meeting.id)) or 0
    if count >= MAX_DOCUMENTS_PER_MEETING:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "too_many_documents",
            f"К встрече можно прикрепить не больше {MAX_DOCUMENTS_PER_MEETING} документов",
        )
    kind = _kind(filename, content_type)
    if kind is None:
        raise ApiError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "unsupported_document",
            "Поддерживаются PDF, DOCX, TXT и MD",
        )
    data = stream.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ApiError(status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large", "Документ больше 20 МБ")
    try:
        text = extract_text(data, kind)
    except Exception as e:  # noqa: BLE001 — битый PDF/DOCX
        raise ApiError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_document", "Не удалось прочитать документ"
        ) from e
    if not text:
        raise ApiError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "unsupported_document",
            "В документе нет текста (возможно, это скан без распознавания)",
        )
    doc = MeetingDocument(meeting_id=meeting.id, filename=filename[:255] or "документ", text=text)
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def get_document(db: Session, meeting: Meeting, document_id: uuid.UUID) -> MeetingDocument:
    doc = db.scalar(
        select(MeetingDocument).where(
            MeetingDocument.id == document_id, MeetingDocument.meeting_id == meeting.id
        )
    )
    if doc is None:
        raise not_found("Документ не найден")
    return doc


# ---------------------------------------------------------------- подсказки для нейросети

_NOISE = {"ООО", "ОАО", "ЗАО", "ПАО", "АО", "ИП", "РФ", "НДС", "ФЗ"}
_TERM = re.compile(r"(?:[«\"]([^»\"]{3,60})[»\"])|\b([А-ЯЁA-Z][\w\-]*(?:\s+[А-ЯЁA-Z][\w\-]*){0,2})")


def key_terms(texts: list[str], limit: int = 100) -> list[str]:
    """Названия и имена из документов — подсказка модели расшифровки, как их писать.

    Берём то, что в кавычках, и слова с заглавной буквы не в начале предложения;
    оставляем самые частые. Простая эвристика, но названия компаний и фамилии ловит.
    """
    counts: Counter[str] = Counter()
    for text in texts:
        for m in _TERM.finditer(text):
            if m.group(1):
                term = m.group(1).strip()
            else:
                term = m.group(2).strip()
                start = m.start()
                prev = text[max(0, start - 3) : start]
                at_sentence_start = start == 0 or re.search(r"[.!?\n]\s*$", prev)
                if at_sentence_start:
                    # «Потом Иван Сидоров…»: первое слово заглавное из-за начала предложения.
                    words = term.split()
                    if len(words) < 3:
                        continue
                    term = " ".join(words[1:])
            if len(term) < 3 or len(term) > 100 or term.upper() in _NOISE:
                continue
            counts[term] += 1
    return [t for t, _ in counts.most_common(limit)]


def documents_for_prompt(docs: list[tuple[str, str]], budget_chars: int = 120_000) -> str:
    """Склеивает документы для модели итогов, деля бюджет поровну, если всё не помещается."""
    if not docs:
        return ""
    per_doc = max(2_000, budget_chars // len(docs))
    parts = []
    for name, text in docs:
        body = text if len(text) <= per_doc else text[:per_doc] + "\n[…документ обрезан…]"
        parts.append(f"=== Документ «{name}» ===\n{body}")
    return "\n\n".join(parts)
