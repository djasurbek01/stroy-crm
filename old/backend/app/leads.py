"""Приём заявок: общая логика для публичной формы и Telegram-бота."""
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, telegram
from .crm_engine import ensure_default, event
from .crm_models import Deal, Pipeline, Stage
from .models import Counterparty, Organization, User

SOURCES = {"site": "Сайт", "telegram": "Telegram", "manual": "Вручную"}
DUPLICATE_WINDOW = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


def normalize_phone(phone: str) -> str:
    """+7 900 123-45-67, 8 900..., 9001234567 приводятся к одному виду для поиска дублей."""
    d = digits(phone)
    if len(d) == 11 and d[0] in "78":
        d = d[1:]
    return d


def new_key() -> str:
    return secrets.token_urlsafe(18)


def org_by_key(db: Session, key: str) -> Organization | None:
    if not key or len(key) > 60:
        return None
    return db.scalar(select(Organization).where(Organization.public_key == key))


def find_phone_in_text(text: str) -> str:
    match = re.search(r"(?:\+?7|8)?[\s(\-]*\d{3}[\s)\-]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}", text or "")
    return match.group(0).strip() if match else ""


def create_lead(
    db: Session,
    org: Organization,
    name: str,
    phone: str,
    email: str,
    message: str,
    source: str,
    extra: str = "",
) -> tuple[Deal, bool]:
    """Создаёт заявку в «Неразобранном». Повторная заявка того же человека за сутки дописывается в прежнюю.

    Возвращает (сделка, создана_новая).
    """
    ensure_default(db, org.id)
    name = (name or "").strip()[:120] or "Без имени"
    phone = (phone or "").strip()[:50]
    email = (email or "").strip()[:200]
    message = (message or "").strip()[:2000]

    key = normalize_phone(phone)
    party = None
    candidates = db.scalars(select(Counterparty).where(Counterparty.organization_id == org.id))
    for item in candidates:
        if key and normalize_phone(item.phone) == key:
            party = item
            break
        if email and item.email and item.email.lower() == email.lower():
            party = item
            break
    if party is None:
        party = Counterparty(organization_id=org.id, name=name, kind="customer", phone=phone, email=email)
        db.add(party)
        db.flush()

    since = _now() - DUPLICATE_WINDOW
    existing = db.scalar(
        select(Deal)
        .where(Deal.organization_id == org.id, Deal.counterparty_id == party.id, Deal.unsorted.is_(True), Deal.created_at >= since)
        .order_by(Deal.id.desc())
    )
    details = " · ".join(x for x in (SOURCES.get(source, source), phone, email, extra) if x)
    if existing is not None:
        event(db, existing, "note", f"Повторная заявка: {message or 'без текста'} ({details})")
        _notify(db, org, f"Повторная заявка от {name}: {message[:100] or 'без текста'}")
        db.commit()
        return existing, False

    pipeline = db.scalar(select(Pipeline).where(Pipeline.organization_id == org.id).order_by(Pipeline.position, Pipeline.id))
    stage = db.scalar(select(Stage).where(Stage.pipeline_id == pipeline.id).order_by(Stage.position, Stage.id))
    title = f"Заявка: {name}"
    deal = Deal(
        organization_id=org.id,
        pipeline_id=pipeline.id,
        stage_id=stage.id,
        title=title[:300],
        counterparty_id=party.id,
        unsorted=True,
        source=source,
    )
    db.add(deal)
    db.flush()
    event(db, deal, "created", f"Заявка получена ({details})")
    if message:
        event(db, deal, "note", message)
    _notify(db, org, f"Новая заявка: {name}. {message[:100]}".strip())
    db.commit()
    return deal, True


def _notify(db: Session, org: Organization, text: str) -> None:
    people = db.scalars(select(User.id).where(User.organization_id == org.id, User.role.in_(("owner", "manager")))).all()
    telegram.notify_users(db, people, text)
