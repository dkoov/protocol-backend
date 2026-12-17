import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.task import TaskInput, TaskList, TaskOut, TaskPage, TaskPatch
from app.services import meetings as meetings_svc
from app.services import tasks as svc

router = APIRouter(tags=["tasks"])


def to_task_out(t) -> TaskOut:  # noqa: ANN001
    return TaskOut(
        id=t.id,
        meeting_id=t.meeting_id,
        meeting_title=t.meeting.title,
        title=t.title,
        assignee=t.assignee,
        due_date=t.due_date,
        is_done=t.is_done,
        source=t.source,
        created_at=t.created_at,
        done_at=t.done_at,
    )


@router.get("/tasks", response_model=TaskPage)
def list_tasks(
    user: CurrentUser,
    db: DbSession,
    done: bool | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TaskPage:
    items, next_cursor = svc.list_tasks(db, user, done=done, cursor=cursor, limit=limit)
    active, finished = svc.counts(db, user)
    return TaskPage(
        items=[to_task_out(t) for t in items],
        active_count=active,
        done_count=finished,
        next_cursor=next_cursor,
    )


@router.get("/meetings/{meeting_id}/tasks", response_model=TaskList)
def list_meeting_tasks(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> TaskList:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    return TaskList(items=[to_task_out(t) for t in svc.list_meeting_tasks(db, meeting)])


@router.post("/meetings/{meeting_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_task(meeting_id: uuid.UUID, body: TaskInput, user: CurrentUser, db: DbSession) -> TaskOut:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    task = svc.create_task(db, meeting, title=body.title, assignee=body.assignee, due_date=body.due_date)
    return to_task_out(task)


@router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: uuid.UUID, body: TaskPatch, user: CurrentUser, db: DbSession) -> TaskOut:
    task = svc.get_task(db, user, task_id)
    return to_task_out(svc.update_task(db, task, body.model_dump(exclude_unset=True, by_alias=False)))


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    svc.delete_task(db, svc.get_task(db, user, task_id))
