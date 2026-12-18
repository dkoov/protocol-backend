from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

from app import legal
from app.admin import setup_admin
from app.api import auth, billing, documents, meetings, tasks, transcript, users
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.services.queue import resume_interrupted_processing

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    if settings.queue_backend == "inline":
        # Фоновые потоки не переживают перезапуск — доделываем прерванные обработки.
        resume_interrupted_processing()
    yield


app = FastAPI(
    title="Протокол API",
    version="0.1.0",
    description="Сервер приложения «Протокол». Контракт: openapi.yaml в корне репозитория.",
    lifespan=lifespan,
)
install_error_handlers(app)

v1 = APIRouter(prefix="/v1")
v1.include_router(auth.router)
v1.include_router(users.router)
v1.include_router(meetings.router)
v1.include_router(transcript.router)
v1.include_router(tasks.router)
v1.include_router(documents.router)
v1.include_router(billing.router)
app.include_router(v1)
app.include_router(legal.router)
setup_admin(app)


@app.get("/health", tags=["service"])
def health() -> dict[str, str]:
    return {"status": "ok"}
