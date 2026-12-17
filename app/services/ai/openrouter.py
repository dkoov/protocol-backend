"""Клиент OpenRouter: расшифровка речи и запросы к языковой модели.

Документация: https://openrouter.ai/docs/guides/overview/multimodal/stt
Ключ — `OPENROUTER_API_KEY` в `.env`. Модели задаются там же, см. `core/config.py`.
"""

import base64
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from app.services.ai.types import AiError

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504, 524, 529}


class OpenRouterClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout_sec: float = 180.0,
        retries: int = 2,
        http: httpx.Client | None = None,
    ):
        if not api_key:
            raise AiError("Не настроен ключ нейросети на сервере")
        self._http = http or httpx.Client(timeout=timeout_sec)
        self._base = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": "https://github.com/dkoov/protokol",
            "X-Title": "Protokol",
        }
        self._retries = retries

    # ------------------------------------------------------------ расшифровка

    def transcribe(
        self,
        audio_path: Path,
        *,
        model: str,
        language: str | None,
        extra: dict[str, Any] | None = None,
        keyterms: list[str] | None = None,
    ) -> dict[str, Any]:
        """Расшифровка с метками времени и спикерами. Возвращает ответ `verbose_json` как есть.

        [keyterms] — названия и имена из документов встречи: подсказка, как их писать.
        """
        body: dict[str, Any] = {
            "model": model,
            "input_audio": {
                "data": base64.b64encode(audio_path.read_bytes()).decode(),
                "format": audio_path.suffix.lstrip(".").lower(),
            },
            "response_format": "verbose_json",
            "timestamp_granularities": ["segment", "word"],
        }
        if language:
            body["language"] = language
        if keyterms:
            body["keyterms"] = [t[:100] for t in keyterms[:1000]]
        if extra:
            body = _deep_merge(body, extra)
        return self._post("/audio/transcriptions", body)

    # ------------------------------------------------------------ языковая модель

    def chat_json(self, *, model: str, system: str, user: str, temperature: float = 0.2) -> dict[str, Any]:
        """Запрос к модели, которая должна ответить одним JSON-объектом."""
        body = {
            "model": model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        data = self._post("/chat/completions", body)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise AiError("Нейросеть вернула пустой ответ") from e
        return parse_json_object(content)

    # ------------------------------------------------------------ транспорт

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        last_error = "нет ответа"
        last_status: int | None = None
        for attempt in range(self._retries + 1):
            try:
                resp = self._http.post(self._base + path, json=body, headers=self._headers)
            except httpx.HTTPError as e:
                last_error = f"сеть: {e.__class__.__name__}"
                log.warning("openrouter %s: %s (попытка %d)", path, last_error, attempt + 1)
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError as e:
                        raise AiError("Нейросеть вернула непонятный ответ") from e
                last_status = resp.status_code
                last_error = f"{resp.status_code} {_error_message(resp)}"
                log.warning("openrouter %s: %s (попытка %d)", path, last_error, attempt + 1)
                if resp.status_code not in RETRY_STATUSES:
                    break
            if attempt < self._retries:
                time.sleep(2 * (attempt + 1))
        raise AiError(_user_message(last_error), status_code=last_status)


def parse_json_object(text: str) -> dict[str, Any]:
    """Модели иногда оборачивают JSON в ```json ... ``` или добавляют слова вокруг — достаём объект."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise AiError("Нейросеть вернула ответ не в том формате") from None
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as e:
            raise AiError("Нейросеть вернула ответ не в том формате") from e
    if not isinstance(value, dict):
        raise AiError("Нейросеть вернула ответ не в том формате")
    return value


def _error_message(resp: httpx.Response) -> str:
    try:
        return str(resp.json()["error"]["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return resp.text[:300]


def _user_message(technical: str) -> str:
    if technical.startswith("402"):
        return "Закончились деньги на счёте нейросети"
    if technical.startswith(("401", "403")):
        return "Сервер не смог авторизоваться в нейросети"
    if technical.startswith("413"):
        return "Запись слишком большая для нейросети"
    return f"Нейросеть недоступна ({technical})"


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
