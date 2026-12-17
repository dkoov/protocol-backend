from dataclasses import dataclass, field
from datetime import date


class AiError(Exception):
    """Ошибка обработки.

    Текст попадает пользователю в `Meeting.error`, поэтому по-русски и без технических деталей.
    """


@dataclass
class ResultSpeaker:
    id: str
    name: str


@dataclass
class ResultSegment:
    speaker_id: str
    start_ms: int
    end_ms: int
    text: str


@dataclass
class ResultTask:
    title: str
    assignee: str | None
    due_date: date | None


@dataclass
class ProcessingResult:
    """Всё, что пайплайн кладёт во встречу. Один формат и для настоящей, и для демо-обработки."""

    speakers: list[ResultSpeaker]
    segments: list[ResultSegment]
    overview: str
    decisions: list[str] = field(default_factory=list)
    tasks: list[ResultTask] = field(default_factory=list)
