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
