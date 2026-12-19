"""Пример встречи для локального режима без внешнего распознавания."""

import time
from dataclasses import dataclass
from datetime import date, timedelta

from app.models import Meeting, MeetingStatus
from app.services.ai.types import (
    Document,
    ProcessingResult,
    Progress,
    ResultSegment,
    ResultSpeaker,
    ResultTask,
    ResultTopic,
    Summary,
)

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


def simulate_meeting(
    meeting: Meeting, documents: list[Document], stage_sec: float, progress: Progress
) -> ProcessingResult:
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
        summary=demo_summary(documents),
    )


def demo_summary(documents: list[Document]) -> Summary:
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
