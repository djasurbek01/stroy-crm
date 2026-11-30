"""Фоновый процесс Telegram: принимает /start <код> и рассылает очередь уведомлений.

Запуск: python -m app.telegram_poll (под supervisor). Нужны STROY_TG_TOKEN и STROY_TG_BOT.
"""
import logging
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from datetime import timedelta

from . import leads, ratelimit, telegram
from .db import SessionLocal
from .models import User
from .sec_models import TelegramLead

log = logging.getLogger("stroy.telegram")

OUTBOX_PERIOD = 3  # секунд между проверками очереди


def handle_update(db: Session, update: dict) -> None:
    message = update.get("message") or {}
    text = (message.get("text") or "").strip()
    chat_id = (message.get("chat") or {}).get("id")
    if not chat_id:
        return
    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        arg = parts[1].strip() if len(parts) > 1 else ""
        if arg.startswith("lead_"):
            return _start_lead_chat(db, chat_id, arg[5:])
    elif text and not text.startswith("/"):
        return _lead_message(db, chat_id, text, message.get("from") or {})
    if not text.startswith("/start"):
        return
    parts = text.split(maxsplit=1)
    code = parts[1].strip() if len(parts) > 1 else ""
    user = db.scalar(select(User).where(User.telegram_link_code == code)) if code else None
    if user is None:
        telegram.enqueue(
            db,
            chat_id,
            "Не получилось подключить. Откройте Стройку, раздел «Команда», и нажмите «Подключить Telegram» ещё раз.",
        )
        db.commit()
        return
    user.telegram_chat_id = chat_id
    user.telegram_link_code = None
    telegram.enqueue(db, chat_id, f"Готово, {user.name}. Сюда будут приходить уведомления из Стройки.")
    db.commit()


def _start_lead_chat(db: Session, chat_id: int, key: str) -> None:
    org = leads.org_by_key(db, key)
    if org is None:
        telegram.enqueue(db, chat_id, "Эта ссылка больше не работает.")
        db.commit()
        return
    row = db.get(TelegramLead, chat_id)
    if row is None:
        db.add(TelegramLead(chat_id=chat_id, organization_id=org.id))
    else:
        row.organization_id = org.id
    telegram.enqueue(db, chat_id, f"Здравствуйте! Это {org.name}. Опишите, что нужно построить, и оставьте телефон: мы свяжемся с вами.")
    db.commit()


def _lead_message(db: Session, chat_id: int, text: str, sender: dict) -> None:
    """Сообщение от клиента, пришедшего по ссылке приёма заявок. От чужих чатов ничего не берём."""
    row = db.get(TelegramLead, chat_id)
    if row is None:
        return
    try:
        ratelimit.check(db, "lead:chat", str(chat_id), 10, timedelta(hours=1))
    except Exception:
        return
    ratelimit.hit(db, "lead:chat", str(chat_id))
    org = db.get(leads.Organization, row.organization_id)
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) or sender.get("username") or "Клиент из Telegram"
    extra = f"@{sender['username']}" if sender.get("username") else ""
    leads.create_lead(db, org, name, leads.find_phone_in_text(text), "", text, "telegram", extra=extra)
    telegram.enqueue(db, chat_id, "Спасибо! Заявка принята, мы свяжемся с вами.")
    db.commit()


def outbox_loop() -> None:
    while True:
        try:
            with SessionLocal() as db:
                telegram.flush_outbox(db)
        except Exception as exc:
            log.warning("outbox failed: %s", type(exc).__name__)
        time.sleep(OUTBOX_PERIOD)


def poll_loop() -> None:
    offset = 0
    while True:
        try:
            result = telegram.api_call(
                "getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": ["message"]}, timeout=40
            )
            for update in result.get("result", []):
                offset = update["update_id"] + 1
                with SessionLocal() as db:
                    handle_update(db, update)
        except Exception as exc:
            log.warning("poll failed: %s", type(exc).__name__)
            time.sleep(5)


def run() -> None:
    threading.Thread(target=outbox_loop, daemon=True).start()
    poll_loop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if not telegram.enabled():
        raise SystemExit("STROY_TG_TOKEN и STROY_TG_BOT не заданы")
    run()
