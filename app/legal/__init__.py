"""Политика конфиденциальности и пользовательское соглашение — публичные страницы.

Адреса: `/legal/privacy` и `/legal/terms` (на сервере — https://dkoov.ru/protokol/legal/…).
Ссылки на них есть в приложении (регистрация, «Конфиденциальность») и нужны для RuStore.
Тексты лежат рядом в .html — правятся без изменения кода.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(prefix="/legal", tags=["legal"], include_in_schema=False)
PAGES = Path(__file__).parent


def _page(name: str) -> HTMLResponse:
    body = (PAGES / f"{name}.html").read_text(encoding="utf-8")
    return HTMLResponse(f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Протокол</title>
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:760px;margin:0 auto;
padding:24px 20px 48px;line-height:1.55;color:#1f2937;background:#fff}}h1{{font-size:26px}}
h2{{font-size:19px;margin-top:28px}}li{{margin:4px 0}}.muted{{color:#6b7280;font-size:14px}}</style>
</head><body>{body}</body></html>""")


@router.get("/privacy", response_class=HTMLResponse)
def privacy() -> HTMLResponse:
    return _page("privacy")


@router.get("/terms", response_class=HTMLResponse)
def terms() -> HTMLResponse:
    return _page("terms")
