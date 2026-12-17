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


def enqueue_processing(meeting_id: uuid.UUID, mode: str = "full") -> None:
    """`mode`: `full` — обработать запись целиком, `resummarize` — только пересчитать итоги."""
    settings = get_settings()
    if settings.queue_backend == "rq":
        from redis import Redis
        from rq import Queue

        queue = Queue(QUEUE_NAME, connection=Redis.from_url(settings.redis_url))
        queue.enqueue(JOB_PATH, str(meeting_id), mode, job_timeout=60 * 60)
        log.info("meeting %s: %s поставлена в очередь rq", meeting_id, mode)
        return

    from app.services.processing import process_meeting

    if settings.queue_backend == "sync":
        process_meeting(str(meeting_id), mode)
        return

    thread = threading.Thread(target=_run_limited, args=(str(meeting_id), mode), daemon=True)
    thread.start()
    log.info("meeting %s: %s поставлена в очередь", meeting_id, mode)


_slots: threading.BoundedSemaphore | None = None
_slots_lock = threading.Lock()


def _run_limited(meeting_id: str, mode: str) -> None:
    """Не больше MAX_PARALLEL_PROCESSING обработок одновременно, остальные ждут своей очереди."""
    global _slots
    with _slots_lock:
        if _slots is None:
            _slots = threading.BoundedSemaphore(max(1, get_settings().max_parallel_processing))
    from app.services.processing import process_meeting

    with _slots:
        process_meeting(meeting_id, mode)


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
        jobs = []
        for m in meetings:
            # Пересчёт итогов (расшифровка уже есть) доделываем пересчётом, остальное — целиком.
            if m.status == MeetingStatus.SUMMARIZING and m.summary_overview is not None and m.segments:
                jobs.append((m.id, "resummarize"))
            else:
                m.status = MeetingStatus.UPLOADED
                jobs.append((m.id, "full"))
            m.progress = 0.0
        db.commit()
    except Exception:  # noqa: BLE001 — например, база ещё без таблиц до первой миграции
        log.warning("не удалось проверить прерванные обработки", exc_info=True)
        return 0
    finally:
        db.close()
    for mid, mode in jobs:
        enqueue_processing(mid, mode)
    if jobs:
        log.info("возобновлено обработок: %d", len(jobs))
    return len(jobs)
