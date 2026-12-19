"""Обработка записи встречи: точка входа для очереди.

Два режима (`AI_PROVIDER` в `.env`):
- `fake` — этапы переключаются по таймеру, встреча наполняется демо-разговором. Для разработки,
  тестов и как запасной вариант на защите.
- `openrouter` — настоящая обработка, см. `services/ai/pipeline.py`.

Оба режима отдают `ProcessingResult`, а сохраняется он одинаково — клиенту разницы нет.

Задачи очереди:
- `full` — обработка загруженной записи целиком (после `POST /audio`);
- `resummarize` — только итоги по готовой расшифровке и текущим документам (после `POST /resummarize`).
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import Meeting, MeetingStatus, Segment, Speaker, Task, TaskSource
from app.models.common import utcnow
from app.services import billing
from app.services.ai.types import (
    AiError,
    ProcessingResult,
    ResultSegment,
    ResultSpeaker,
    ResultTask,
    ResultTopic,
    Summary,
)
from app.services.storage import delete_file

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
DEMO_TOPICS = (
    ("Воронка продаж за неделю", "Встреч было двенадцать, КП отправлено по пяти, конверсия выросла до 38%."),
    (
        "Сделка с «Альфой»",
        "Клиент ждёт обновлённое КП и просит скидку 15%. Без согласования с финансами "
        "больше 10% давать нельзя — так и напишем, КП отправит Олег до четверга.",
    ),
    (
        "Зависшие сделки и отчётность",
        "«Вектор» молчит вторую неделю — повторный обзвон до пятницы. "
        "Еженедельный отчёт по воронке переносится на понедельник, 9:30.",
    ),
)
DEMO_TASKS = (
    ("Подготовить КП для «Альфы»", 1, 1),
    ("Обзвонить зависшие сделки по «Вектору»", 2, 2),
    ("Обновить шаблон отчёта по воронке", 0, 4),
)


class ProcessingCancelled(Exception):
    """Обработку остановили: встречи больше нет."""


def process_meeting(meeting_id: str, mode: str = "full") -> None:
    """Точка входа для очереди. Принимает строки, чтобы задача сериализовалась в rq."""
    mid = uuid.UUID(meeting_id)
    settings = get_settings()
    db = SessionLocal()
    try:
        meeting = db.get(Meeting, mid)
        if meeting is None:
            log.warning("meeting %s: не найдена, пропускаем", mid)
            return
        expected = MeetingStatus.SUMMARIZING if mode == "resummarize" else MeetingStatus.UPLOADED
        if meeting.status != expected:
            log.warning("meeting %s: статус %s, задача %s не нужна", mid, meeting.status, mode)
            return

        def progress(status: MeetingStatus, value: float) -> None:
            # Встречу удалили (пользователь нажал «Остановить») — дальше не распознаём, минуты не тратим.
            if db.scalar(select(Meeting.id).where(Meeting.id == mid)) is None:
                raise ProcessingCancelled
            _set_status(db, meeting, status, value)

        documents = [(d.filename, d.text) for d in meeting.documents]
        if mode == "resummarize":
            summary = _resummarize(meeting, documents, settings, progress)
            _save_summary(db, meeting, summary)
        else:
            if settings.ai_provider == "openrouter":
                result = _run_openrouter(meeting, documents, settings, progress)
            else:
                result = _run_fake(meeting, documents, settings.fake_stage_sec, progress)
            _save_result(db, meeting, result)
        meeting.error = None
        if mode == "full" and not settings.keep_audio and meeting.audio_path:
            delete_file(meeting.audio_path)
            meeting.audio_path = None
        _set_status(db, meeting, MeetingStatus.READY, 1.0)
        log.info("meeting %s: задача %s завершена", mid, mode)
    except Exception as e:  # noqa: BLE001 — любую ошибку пайплайна фиксируем в статусе
        db.rollback()
        meeting = db.get(Meeting, mid)
        if meeting is None:
            # Пользователь остановил обработку — встречу удалили, пока мы работали.
            log.info("meeting %s: обработка остановлена пользователем", mid)
        else:
            log.exception("meeting %s: обработка упала", mid)
            message = str(e) if isinstance(e, AiError) else "Внутренняя ошибка обработки"
            if mode == "resummarize" and meeting.summary_overview is not None:
                # Старые итоги на месте — встреча остаётся рабочей, просто пересчёт не удался.
                meeting.status = MeetingStatus.READY
                meeting.error = f"Не удалось обновить итоги: {message}"
            else:
                meeting.status = MeetingStatus.FAILED
                meeting.error = message
                # Протокола нет — минуты за эту встречу возвращаем.
                billing.refund_minutes(meeting.user, meeting)
            meeting.updated_at = utcnow()
            db.commit()
    finally:
        db.close()


def make_client(settings):  # noqa: ANN001, ANN201 — отдельная функция, чтобы тесты подменяли клиента
    from app.services.ai.openrouter import OpenRouterClient

    return OpenRouterClient(settings.openrouter_api_key, base_url=settings.openrouter_base_url)


def _run_openrouter(meeting: Meeting, documents, settings, progress) -> ProcessingResult:  # noqa: ANN001
    from app.services.ai.pipeline import run_pipeline

    if not meeting.audio_path or not Path(meeting.audio_path).exists():
        raise AiError("Файл записи не найден на сервере")
    return run_pipeline(
        Path(meeting.audio_path),
        meeting_date=meeting.started_at.date(),
        documents=documents,
        settings=settings,
        client=make_client(settings),
        progress=progress,
        language=meeting.language,
    )


def _resummarize(meeting: Meeting, documents, settings, progress) -> Summary:  # noqa: ANN001
    speakers = [ResultSpeaker(s.id, s.name) for s in meeting.speakers]
    segments = [ResultSegment(s.speaker_id, s.start_ms, s.end_ms, s.text) for s in meeting.segments]
    if not segments:
        raise AiError("Нет расшифровки, итоги пересчитать нельзя")
    progress(MeetingStatus.SUMMARIZING, 0.1)
    if settings.ai_provider == "openrouter":
        from app.services.ai.pipeline import summarize

        summary = summarize(
            speakers, segments, meeting.started_at.date(), documents, settings, make_client(settings)
        )
    else:
        time.sleep(settings.fake_stage_sec)
        summary = _fake_summary(documents)
    progress(MeetingStatus.SUMMARIZING, 1.0)
    return summary


def _run_fake(meeting: Meeting, documents, stage_sec: float, progress) -> ProcessingResult:  # noqa: ANN001
    for stage in STAGES:
        progress(stage, 0.0)
        for step in range(1, PROGRESS_STEPS + 1):
            time.sleep(stage_sec / PROGRESS_STEPS)
            progress(stage, step / PROGRESS_STEPS)

    total_ms = max(meeting.duration_sec, 1) * 1000
    slot = total_ms // len(DEMO_SEGMENTS)
    return ProcessingResult(
        speakers=[ResultSpeaker(id=f"spk_{i}", name=name) for i, name in enumerate(DEMO_SPEAKERS)],
        segments=[
            ResultSegment(f"spk_{d.speaker}", i * slot, min((i + 1) * slot - 200, total_ms), d.text)
            for i, d in enumerate(DEMO_SEGMENTS)
        ],
        summary=_fake_summary(documents),
    )


def _fake_summary(documents) -> Summary:  # noqa: ANN001
    today = date.today()
    decisions = list(DEMO_DECISIONS)
    if documents:
        # В демо-режиме показываем, что документы дошли до обработки.
        names = ", ".join(f"«{name}»" for name, _ in documents)
        decisions.append(f"Учесть приложенные документы: {names}")
    return Summary(
        overview=DEMO_OVERVIEW,
        decisions=decisions,
        topics=[ResultTopic(title, text) for title, text in DEMO_TOPICS],
        tasks=[
            ResultTask(title, DEMO_SPEAKERS[speaker], today + timedelta(days=due_in_days))
            for title, speaker, due_in_days in DEMO_TASKS
        ],
    )


def _set_status(db, meeting: Meeting, status: MeetingStatus, progress: float) -> None:  # noqa: ANN001
    meeting.status = status
    meeting.progress = progress
    meeting.updated_at = utcnow()
    db.commit()


def _save_result(db, meeting: Meeting, result: ProcessingResult) -> None:  # noqa: ANN001
    """Кладёт результат во встречу. Можно вызывать повторно: прошлый результат заменяется."""
    for seg in list(meeting.segments):
        db.delete(seg)
    db.flush()
    for sp in list(meeting.speakers):
        db.delete(sp)
    db.flush()
    db.add_all(
        Speaker(meeting_id=meeting.id, id=s.id, name=s.name, color_index=i)
        for i, s in enumerate(result.speakers)
    )
    db.flush()  # спикеры должны попасть в базу раньше реплик (внешний ключ)
    db.add_all(
        Segment(
            meeting_id=meeting.id,
            id=f"seg_{i}",
            speaker_id=seg.speaker_id,
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            text=seg.text,
        )
        for i, seg in enumerate(result.segments)
    )
    _save_summary(db, meeting, result.summary)


def _save_summary(db, meeting: Meeting, summary: Summary) -> None:  # noqa: ANN001
    meeting.summary_overview = summary.overview
    meeting.summary_decisions = list(summary.decisions)
    meeting.summary_topics = [{"title": t.title, "summary": t.summary} for t in summary.topics]
    # Задачи, найденные прошлой обработкой, заменяем; добавленные руками не трогаем.
    for task in list(meeting.tasks):
        if task.source == TaskSource.EXTRACTED:
            db.delete(task)
    db.add_all(
        Task(
            meeting_id=meeting.id,
            user_id=meeting.user_id,
            title=t.title,
            assignee=t.assignee,
            due_date=t.due_date,
            source=TaskSource.EXTRACTED,
        )
        for t in summary.tasks
    )
    db.commit()
