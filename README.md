# Бэкенд «Протокол»

FastAPI + SQLAlchemy + Alembic. Реализует контракт `../openapi.yaml`.

Обработка записи (расшифровка → разделение по голосам → итоги) пока фейковая:
этапы переключаются по таймеру, а встреча наполняется демо-содержимым.
Настоящий пайплайн (Whisper → pyannote → LLM) подключится позже с теми же статусами.

## Быстрый запуск без инфраструктуры

Нужен только Python 3.12 и [uv](https://docs.astral.sh/uv/). База — SQLite, обработка — в фоновом потоке.

```bash
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Документация: http://localhost:8000/docs. Из эмулятора Android сервер виден как `http://10.0.2.2:8000`,
с телефона — по IP компьютера в той же Wi-Fi-сети (`--host 0.0.0.0`).

## Полный запуск через Docker

Postgres, Redis, API и воркер очереди:

```bash
cd backend
docker compose up --build
```

## Настройки

Переменные окружения описаны в `.env.example`. Без `.env` работают значения по умолчанию.

## Тесты и линтер

```bash
uv run pytest
uv run ruff check .
```
