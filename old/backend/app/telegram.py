"""Уведомления в Telegram через очередь.

notify_users только кладёт сообщения в таблицу, а отправляет фоновый процесс (python -m app.telegram_poll).
Поэтому сбой Telegram не задерживает запросы, а сообщения не теряются: неудачные пробуются снова
через 1 минуту, 5 минут, 30 минут и 2 часа, после пятой неудачи помечаются как не доставленные.
Без токена (STROY_TG_TOKEN) ничего не ставится в очередь.
"""
import json
import logging
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import User
from .sec_models import TelegramOutbox

log = logging.getLogger("stroy.telegram")

BACKOFF = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
MAX_ATTEMPTS = len(BACKOFF) + 1


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def enabled() -> bool:
    return bool(config.TG_TOKEN and config.TG_BOT)


def api_call(method: str, payload: dict, timeout: int = 40) -> dict:
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{config.TG_TOKEN}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def send_message(chat_id: int, text: str) -> bool:
    if not config.TG_TOKEN:
        return False
    try:
        api_call("sendMessage", {"chat_id": chat_id, "text": text[:4000]}, timeout=10)
        return True
    except Exception as exc:  # токен в тексте ошибки не логируем
        log.warning("telegram send failed: %s", type(exc).__name__)
        return False


# Подменяется в тестах.
sender = send_message


def enqueue(db: Session, chat_id: int, text: str) -> None:
    db.add(TelegramOutbox(chat_id=chat_id, text=text[:4000]))


def notify_users(db: Session, user_ids, text: str) -> None:
    """Ставит сообщение в очередь тем из сотрудников, кто подключил Telegram. Сам ничего не отправляет."""
    if not config.TG_TOKEN:
        return
    queued = False
    for user_id in set(user_ids):
        user = db.get(User, user_id) if user_id else None
        if user is not None and user.telegram_chat_id:
            enqueue(db, user.telegram_chat_id, text)
            queued = True
    if queued:
        db.commit()


def flush_outbox(db: Session, now: datetime | None = None, limit: int = 50) -> dict[str, int]:
    """Отправляет то, что пора отправить. Возвращает счётчики: sent, retry, failed."""
    now = now or _now()
    rows = db.scalars(
        select(TelegramOutbox)
        .where(TelegramOutbox.sent_at.is_(None), TelegramOutbox.failed.is_(False), TelegramOutbox.next_try_at <= now)
        .order_by(TelegramOutbox.id)
        .limit(limit)
    ).all()
    result = {"sent": 0, "retry": 0, "failed": 0}
    for row in rows:
        if sender(row.chat_id, row.text):
            row.sent_at = now
            result["sent"] += 1
            continue
        row.attempts += 1
        if row.attempts >= MAX_ATTEMPTS:
            row.failed = True
            result["failed"] += 1
        else:
            row.next_try_at = now + BACKOFF[row.attempts - 1]
            result["retry"] += 1
    db.commit()
    return result
