from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from app.models import MeetingStatus

Document = tuple[str, str]  # Имя и содержимое документа
Progress = Callable[[MeetingStatus, float], None]


class AiError(Exception):
    """Ошибка обработки.

    Текст попадает пользователю в `Meeting.error`, поэтому по-русски и без технических деталей.
    [status_code] — HTTP-код ответа нейросети, если ошибка пришла от неё.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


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
class ResultTopic:
    title: str
    summary: str


@dataclass
class Summary:
    overview: str
    decisions: list[str] = field(default_factory=list)
    topics: list[ResultTopic] = field(default_factory=list)
    tasks: list[ResultTask] = field(default_factory=list)


@dataclass
class ProcessingResult:
    """Всё, что пайплайн кладёт во встречу. Один формат и для настоящей, и для демо-обработки."""

    speakers: list[ResultSpeaker]
    segments: list[ResultSegment]
    summary: Summary
