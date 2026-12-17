"""Пайплайн обработки записи.

Сейчас фейковый: этапы `transcribing → diarizing → summarizing` переключаются по таймеру,
а встреча наполняется демо-содержимым. Настоящий пайплайн (Whisper → pyannote → LLM)
подключится сюда же, с теми же статусами — клиенту менять ничего не придётся.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import Meeting, MeetingStatus, Segment, Speaker, Task, TaskSource
from app.models.common import utcnow

log = logging.getLogger(__name__)

STAGES = (MeetingStatus.TRANSCRIBING, MeetingStatus.DIARIZING, MeetingStatus.SUMMARIZING)
PROGRESS_STEPS = 4


@dataclass
class DemoSegment:
    speaker: int
    text: str


# Демо-разговор; тайминги растягиваются под реальную длительность записи.
DEMO_SPEAKERS = ("Спикер 1", "Спикер 2", "Спикер 3")
DEMO_SEGMENTS = (
    DemoSegment(0, "Коллеги, доброе утро. Начнём с воронки за прошлую неделю."),
    DemoSegment(
        1, "Встреч было двенадцать, КП отправили по пяти. Конверсия выросла до тридцати восьми процентов."
    ),
    DemoSegment(0, "Отлично. Что по «Альфе»? Они обещали ответ ещё в среду."),
    DemoSegment(1, "Ждут обновлённое КП. Просят скидку пятнадцать процентов, я пока не соглашался."),
    DemoSegment(2, "Больше десяти без согласования с финансами давать нельзя, предлагаю так и написать."),
    DemoSegment(0, "Согласна. Сможешь подготовить КП до четверга?"),
    DemoSegment(1, "Да, сделаю."),
    DemoSegment(2, "По «Вектору» тишина вторую неделю. Я их обзвоню до пятницы."),
    DemoSegment(0, "Хорошо. И давайте отчёт по воронке переносить на понедельник, на девять тридцать."),
)
DEMO_OVERVIEW = (
    "Обсудили воронку за прошлую неделю: конверсия из встречи в КП выросла до 38%, "
    "но «Альфа» и «Вектор» затягивают ответ. Решили ускорить подготовку КП и "
    "до пятницы провести повторные звонки по зависшим сделкам."
)
DEMO_DECISIONS = (
    "КП для «Альфы» отправляем до четверга, без согласования скидки свыше 10%",
    "Повторные звонки по зависшим сделкам — до пятницы",
    "Еженедельный отчёт по воронке переносим на понедельник, 9:30",
)
DEMO_TASKS = (
    ("Подготовить КП для «Альфы»", 1, 1),
    ("Обзвонить зависшие сделки по «Вектору»", 2, 2),
    ("Обновить шаблон отчёта по воронке", 0, 4),
)


def process_meeting(meeting_id: str) -> None:
    """Точка входа для очереди. Принимает строку, чтобы задача сериализовалась в rq."""
    mid = uuid.UUID(meeting_id)
    stage_sec = get_settings().fake_stage_sec
    db = SessionLocal()
    try:
        meeting = db.get(Meeting, mid)
        if meeting is None:
            log.warning("meeting %s: не найдена, пропускаем", mid)
            return
        if meeting.status != MeetingStatus.UPLOADED:
            log.warning("meeting %s: статус %s, обработка не нужна", mid, meeting.status)
            return

        for stage in STAGES:
            _set_status(db, meeting, stage, 0.0)
            for step in range(1, PROGRESS_STEPS + 1):
                time.sleep(stage_sec / PROGRESS_STEPS)
                _set_status(db, meeting, stage, step / PROGRESS_STEPS)

        _fill_demo_content(db, meeting)
        _set_status(db, meeting, MeetingStatus.READY, 1.0)
        log.info("meeting %s: обработка завершена", mid)
    except Exception as e:  # noqa: BLE001 — любую ошибку пайплайна фиксируем в статусе
        log.exception("meeting %s: обработка упала", mid)
        db.rollback()
        meeting = db.get(Meeting, mid)
        if meeting is not None:
            meeting.status = MeetingStatus.FAILED
            meeting.error = str(e) or e.__class__.__name__
            meeting.updated_at = utcnow()
            db.commit()
    finally:
        db.close()


def _set_status(db, meeting: Meeting, status: MeetingStatus, progress: float) -> None:  # noqa: ANN001
    meeting.status = status
    meeting.progress = progress
    meeting.updated_at = utcnow()
    db.commit()


def _fill_demo_content(db, meeting: Meeting) -> None:  # noqa: ANN001
    speakers = [
        Speaker(meeting_id=meeting.id, id=f"spk_{i}", name=name, color_index=i)
        for i, name in enumerate(DEMO_SPEAKERS)
    ]
    db.add_all(speakers)
    db.flush()  # спикеры должны попасть в базу раньше реплик (внешний ключ)

    total_ms = max(meeting.duration_sec, 1) * 1000
    slot = total_ms // len(DEMO_SEGMENTS)
    segments = [
        Segment(
            meeting_id=meeting.id,
            id=f"seg_{i}",
            speaker_id=f"spk_{d.speaker}",
            start_ms=i * slot,
            end_ms=min((i + 1) * slot - 200, total_ms),
            text=d.text,
        )
        for i, d in enumerate(DEMO_SEGMENTS)
    ]
    db.add_all(segments)

    meeting.summary_overview = DEMO_OVERVIEW
    meeting.summary_decisions = list(DEMO_DECISIONS)

    today = date.today()
    db.add_all(
        Task(
            meeting_id=meeting.id,
            user_id=meeting.user_id,
            title=title,
            assignee=DEMO_SPEAKERS[speaker],
            due_date=today + timedelta(days=due_in_days),
            source=TaskSource.EXTRACTED,
        )
        for title, speaker, due_in_days in DEMO_TASKS
    )
    db.commit()
