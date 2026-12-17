"""Постановка обработки встречи в очередь.

Три режима (`QUEUE_BACKEND`):
- `inline` — фоновый поток внутри процесса сервера; ничего ставить не нужно, для разработки;
- `rq`     — задача уходит в Redis, выполняет отдельный процесс `rq worker processing`;
- `sync`   — выполняется прямо в запросе; только для тестов.
"""

import logging
import threading
import uuid

from app.core.config import get_settings

log = logging.getLogger(__name__)

QUEUE_NAME = "processing"
JOB_PATH = "app.services.processing.process_meeting"


def enqueue_processing(meeting_id: uuid.UUID) -> None:
    settings = get_settings()
    if settings.queue_backend == "rq":
        from redis import Redis
        from rq import Queue

        queue = Queue(QUEUE_NAME, connection=Redis.from_url(settings.redis_url))
        queue.enqueue(JOB_PATH, str(meeting_id), job_timeout=60 * 60)
        log.info("meeting %s: поставлена в очередь rq", meeting_id)
        return

    from app.services.processing import process_meeting

    if settings.queue_backend == "sync":
        process_meeting(str(meeting_id))
        return

    thread = threading.Thread(target=process_meeting, args=(str(meeting_id),), daemon=True)
    thread.start()
    log.info("meeting %s: обработка запущена в фоновом потоке", meeting_id)


def resume_interrupted_processing() -> int:
    """Встречи, застрявшие посреди обработки после перезапуска сервера, ставит в очередь заново."""
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models import Meeting, MeetingStatus

    stuck = (
        MeetingStatus.UPLOADED,
        MeetingStatus.TRANSCRIBING,
        MeetingStatus.DIARIZING,
        MeetingStatus.SUMMARIZING,
    )
    db = SessionLocal()
    try:
        meetings = list(db.scalars(select(Meeting).where(Meeting.status.in_([s.value for s in stuck]))))
        for m in meetings:
            m.status = MeetingStatus.UPLOADED
            m.progress = 0.0
        db.commit()
        ids = [m.id for m in meetings]
    except Exception:  # noqa: BLE001 — например, база ещё без таблиц до первой миграции
        log.warning("не удалось проверить прерванные обработки", exc_info=True)
        return 0
    finally:
        db.close()
    for mid in ids:
        enqueue_processing(mid)
    if ids:
        log.info("возобновлено обработок: %d", len(ids))
    return len(ids)
