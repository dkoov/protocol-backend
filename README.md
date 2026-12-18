# Бэкенд «Протокол»

FastAPI + SQLAlchemy + Alembic. Реализует контракт `../openapi.yaml`.

Обработка записи (расшифровка → разделение по голосам → итоги) пока фейковая:
этапы переключаются по таймеру, а встреча наполняется демо-содержимым.
Настоящий пайплайн (Whisper → pyannote → LLM) подключится позже с теми же статусами.

## Быстрый запуск без инфраструктуры

Нужен только Python 3.12 и [uv](https://docs.astral.sh/uv/). База - SQLite, обработка - в фоновом потоке.

```bash
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Документация: http://localhost:8000/docs. Из эмулятора Android сервер виден как `http://10.0.2.2:8000`,
с телефона - по IP компьютера в той же Wi-Fi-сети (`--host 0.0.0.0`).

## Полный запуск через Docker

Postgres, Redis, API и воркер очереди:

```bash
cd backend
docker compose up --build
```

## Настройки

Переменные окружения описаны в `.env.example`. Без `.env` работают значения по умолчанию.

## Тесты и линтер

Тесты идут на временной SQLite, обработка в них синхронная (`QUEUE_BACKEND=sync`).

```bash
uv run pytest
uv run ruff check .
```

Прогнать их на Postgres: поднять базу и передать адрес через переменную окружения.

```bash
docker run -d --rm --name pg -e POSTGRES_USER=protokol -e POSTGRES_PASSWORD=protokol -e POSTGRES_DB=protokol -p 55432:5432 postgres:16-alpine
```

```bash
DATABASE_URL=postgresql+psycopg://protokol:protokol@127.0.0.1:55432/protokol uv run pytest
```

## Структура

```
app/
  main.py          точка входа FastAPI, подключение роутеров
  core/            настройки, подключение к базе, безопасность (JWT, bcrypt), формат ошибок
  models/          таблицы SQLAlchemy: users, refresh_tokens, meetings, speakers, segments, tasks
  schemas/         Pydantic-схемы запросов и ответов (camelCase, как в контракте)
  api/             роутеры по разделам контракта: auth, users, meetings, transcript, tasks
  services/        логика: auth, meetings, transcript, tasks, storage (файлы), queue, processing
alembic/           миграции
tests/             pytest, HTTP-тесты через TestClient
```
