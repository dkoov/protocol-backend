import uuid
from datetime import date, datetime

from pydantic import Field

from app.models import TaskSource
from app.schemas.common import ApiModel


class TaskOut(ApiModel):
    id: uuid.UUID
    meeting_id: uuid.UUID
    meeting_title: str
    title: str
    assignee: str | None
    due_date: date | None
    is_done: bool
    source: TaskSource
    created_at: datetime
    done_at: datetime | None


class TaskInput(ApiModel):
    title: str = Field(min_length=1, max_length=500)
    assignee: str | None = Field(default=None, max_length=100)
    due_date: date | None = None


class TaskPatch(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    assignee: str | None = Field(default=None, max_length=100)
    due_date: date | None = None
    is_done: bool | None = None


class TaskPage(ApiModel):
    items: list[TaskOut]
    active_count: int
    done_count: int
    next_cursor: str | None


class TaskList(ApiModel):
    items: list[TaskOut]
