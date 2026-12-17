import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import not_found
from app.models import Meeting, Task, TaskSource, User
from app.models.common import utcnow
from app.services.pagination import decode_cursor, encode_cursor


def _base(user: User):  # noqa: ANN202
    return select(Task).where(Task.user_id == user.id).options(selectinload(Task.meeting))


def counts(db: Session, user: User) -> tuple[int, int]:
    rows = db.execute(
        select(Task.is_done, func.count()).where(Task.user_id == user.id).group_by(Task.is_done)
    ).all()
    by_done = {bool(done): n for done, n in rows}
    return by_done.get(False, 0), by_done.get(True, 0)


def list_tasks(
    db: Session, user: User, *, done: bool | None, cursor: str | None, limit: int
) -> tuple[list[Task], str | None]:
    """Список всех задач пользователя. Порядок стабильный: по дате создания (новые сверху), затем id."""
    stmt = _base(user)
    if done is not None:
        stmt = stmt.where(Task.is_done == done)
    if cursor:
        c_ts, c_id = decode_cursor(cursor)
        stmt = stmt.where((Task.created_at < c_ts) | ((Task.created_at == c_ts) & (Task.id < c_id)))
    stmt = stmt.order_by(Task.created_at.desc(), Task.id.desc()).limit(limit + 1)
    items = list(db.scalars(stmt))

    next_cursor = None
    if len(items) > limit:
        items = items[:limit]
        next_cursor = encode_cursor(items[-1].created_at, items[-1].id)

    # На клиенте активные показываются по сроку, выполненные — по дате выполнения.
    if done is True:
        items.sort(key=lambda t: t.done_at or t.created_at, reverse=True)
    elif done is False:
        items.sort(key=lambda t: (t.due_date is None, t.due_date or date.max, t.created_at))
    return items, next_cursor


def list_meeting_tasks(db: Session, meeting: Meeting) -> list[Task]:
    stmt = (
        select(Task)
        .where(Task.meeting_id == meeting.id)
        .options(selectinload(Task.meeting))
        .order_by(Task.is_done, Task.due_date.is_(None), Task.due_date, Task.created_at)
    )
    return list(db.scalars(stmt))


def get_task(db: Session, user: User, task_id: uuid.UUID) -> Task:
    task = db.scalar(_base(user).where(Task.id == task_id))
    if task is None:
        raise not_found("Задача не найдена")
    return task


def create_task(
    db: Session, meeting: Meeting, *, title: str, assignee: str | None, due_date: date | None
) -> Task:
    task = Task(
        meeting_id=meeting.id,
        user_id=meeting.user_id,
        title=title,
        assignee=assignee,
        due_date=due_date,
        source=TaskSource.MANUAL,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def update_task(db: Session, task: Task, fields: dict) -> Task:
    """`fields` — только переданные поля (из `model_dump(exclude_unset=True)`)."""
    if "title" in fields:
        task.title = fields["title"]
    if "assignee" in fields:
        task.assignee = fields["assignee"]
    if "due_date" in fields:
        task.due_date = fields["due_date"]
    if "is_done" in fields and fields["is_done"] != task.is_done:
        task.is_done = fields["is_done"]
        task.done_at = utcnow() if task.is_done else None
    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: Task) -> None:
    db.delete(task)
    db.commit()
