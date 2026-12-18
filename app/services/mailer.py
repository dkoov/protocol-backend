"""Отправка писем с кодами. SMTP настраивается в .env; без него код пишется в лог (разработка и тесты)."""

import logging
import smtplib
import ssl
import threading
import time
from collections import deque
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

from app.core.config import get_settings

log = logging.getLogger(__name__)

SUBJECTS = {
    "verify_email": "Код подтверждения почты — Протокол",
    "reset_password": "Код для сброса пароля — Протокол",
    "change_email": "Код для смены почты — Протокол",
}
INTROS = {
    "verify_email": "Чтобы закончить регистрацию в «Протоколе», введите код:",
    "reset_password": "Чтобы задать новый пароль в «Протоколе», введите код:",
    "change_email": "Чтобы привязать эту почту к аккаунту «Протокола», введите код:",
}

# Для тестов: последнее «отправленное» письмо по адресу.
last_sent: dict[str, str] = {}


class MailError(Exception):
    """Письмо не ушло. [bad_address] — почтовый сервер отказался принять этот адрес получателя."""

    def __init__(self, bad_address: bool):
        super().__init__("bad address" if bad_address else "mail failed")
        self.bad_address = bad_address


_sent_times: deque[float] = deque()
_sent_lock = threading.Lock()


def _take_hourly_slot() -> bool:
    """Скользящее окно в час. False — лимит исчерпан, письмо не отправляем."""
    limit = get_settings().mail_per_hour
    now = time.monotonic()
    with _sent_lock:
        while _sent_times and now - _sent_times[0] > 3600:
            _sent_times.popleft()
        if len(_sent_times) >= limit:
            return False
        _sent_times.append(now)
        return True


def send_code(email: str, code: str, purpose: str) -> None:
    if not _take_hourly_slot():
        log.warning("достигнут лимит писем в час (%d), письмо не отправлено", get_settings().mail_per_hour)
        raise MailError(bad_address=False)
    try:
        _send(email, code, purpose)
    except smtplib.SMTPRecipientsRefused as e:
        log.warning("почтовый сервер не принял адрес получателя: %s", e)
        raise MailError(bad_address=True) from e
    except (smtplib.SMTPException, OSError) as e:
        log.exception("письмо с кодом не отправлено")
        raise MailError(bad_address=False) from e


def _send(email: str, code: str, purpose: str) -> None:
    settings = get_settings()
    last_sent[email] = code
    if not settings.smtp_enabled:
        log.warning("SMTP не настроен — код для %s (%s): %s", email, purpose, code)
        return

    msg = EmailMessage()
    sender = settings.smtp_from or settings.smtp_user
    name, addr = parseaddr(sender)
    msg["From"] = formataddr((name or "Протокол", addr or settings.smtp_user))
    msg["To"] = email
    msg["Subject"] = SUBJECTS[purpose]
    msg.set_content(
        f"{INTROS[purpose]}\n\n    {code}\n\nКод действует 15 минут.\n"
        "Если вы ничего не запрашивали, просто проигнорируйте это письмо.\n"
    )
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context, timeout=15) as smtp:
            smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.starttls(context=context)
            smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    log.info("письмо с кодом (%s) отправлено", purpose)
