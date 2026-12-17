from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки сервера. Читаются из переменных окружения и файла .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./protokol.db"

    queue_backend: Literal["inline", "rq", "sync"] = "inline"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "dev-secret-change-me-please-32-bytes-min"
    jwt_algorithm: str = "HS256"
    access_token_ttl_sec: int = 3600
    refresh_token_ttl_days: int = 30

    storage_dir: Path = Path("./storage")
    max_upload_mb: int = 500

    # ---- вход ----
    # Подтверждение почты кодом. Если SMTP не настроен, коды пишутся в лог сервера (для разработки).
    email_verification: bool = True
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""  # «Протокол <noreply@...>»; по умолчанию — smtp_user
    # Предохранитель для почтового ящика: больше писем в час не отправляем, чтобы ящик не сочли спамером,
    # даже если кто-то начнёт массово регистрироваться на чужие адреса.
    mail_per_hour: int = 60
    # Внешний адрес API без /v1 — из него собираются redirect URI для VK и Яндекса.
    public_base_url: str = "http://localhost:8000"
    # Куда вернуть пользователя в приложение после входа через VK/Яндекс.
    app_auth_redirect: str = "protokol://auth"
    vk_client_id: str = ""
    vk_service_token: str = ""  # для «конфиденциального» приложения VK; можно не задавать
    yandex_client_id: str = ""
    yandex_client_secret: str = ""

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_user and self.smtp_password)

    # Бесплатные минуты в месяц для нового аккаунта.
    default_minutes_limit: int = 15
    # Минуты в месяц, пока действует «Про».
    pro_minutes_limit: int = 300

    # Оплата: test — своя тестовая страница оплаты на этом сервере (деньги не списываются),
    # yookassa — ЮKassa (в тестовом магазине — тестовые карты, в боевом — настоящие деньги).
    billing_provider: Literal["test", "yookassa"] = "test"
    yookassa_shop_id: str = ""
    yookassa_secret_key: str = ""
    # Куда страница «Оплата прошла» возвращает пользователя.
    app_billing_redirect: str = "protokol://billing"

    fake_stage_sec: float = 3.0
    # Сколько записей обрабатывается одновременно (режим inline). Остальные ждут своей очереди —
    # так несколько пользователей сразу не перегрузят одноядерный сервер.
    max_parallel_processing: int = 2

    # Хранить ли аудио после успешной обработки. По умолчанию нет: остаётся только текст
    # (расшифровка, итоги, задачи), а место на сервере не растёт. Если обработка упала,
    # аудио сохраняется всегда, чтобы её можно было повторить.
    keep_audio: bool = False

    # Обработка записей: fake — демо-текст по таймеру, openrouter — настоящая нейросеть.
    ai_provider: Literal["fake", "openrouter"] = "fake"
    ai_language: str = "ru"
    ai_chunk_sec: int = 300
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Модель расшифровки должна уметь размечать спикеров. Какая справится лучше с русским,
    # показывает проверка: `uv run python -m app.services.ai.check запись.m4a`.
    # Дополнительные поля запроса у провайдеров разные, поэтому они задаются JSON-строкой.
    openrouter_stt_model: str = "elevenlabs/scribe-v2"
    openrouter_stt_extra: str = '{"diarize": true}'
    openrouter_llm_model: str = "openai/gpt-5.6-luna"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
