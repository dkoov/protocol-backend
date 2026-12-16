from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import get_settings

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="Протокол API",
    version="0.1.0",
    description="Сервер приложения «Протокол». Контракт: openapi.yaml в корне репозитория.",
    lifespan=lifespan,
)


@app.get("/health", tags=["service"])
def health() -> dict[str, str]:
    return {"status": "ok"}
