"""Уведомления внутри системы. Одна точка входа: запись в «колокольчик» и, если подключён, дубль в Telegram."""
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import telegram
from .models import User
from .ops_models import Notification


def people(db: Session, organization_id: int, roles: Iterable[str]) -> set[int]:
    """Сотрудники организации с нужными ролями."""
    return set(db.scalars(select(User.id).where(User.organization_id == organization_id, User.role.in_(tuple(roles)))).all())


def push(
    db: Session,
    organization_id: int,
    user_ids: Iterable[int | None],
    text: str,
    *,
    project_id: int | None = None,
    link: str = "",
    dedupe: str | None = None,
    except_user: int | None = None,
) -> int:
    """Создаёт уведомления. dedupe: повторное напоминание с тем же ключом тому же человеку не создаётся.
    except_user: самому автору действия не пишем. Коммит делает вызывающий код. Возвращает число созданных."""
    ids = {uid for uid in user_ids if uid and uid != except_user}
    if not ids:
        return 0
    valid = set(db.scalars(select(User.id).where(User.organization_id == organization_id, User.id.in_(ids))).all())
    created: list[int] = []
    for uid in sorted(valid):
        if dedupe:
            exists = db.scalar(select(Notification.id).where(Notification.user_id == uid, Notification.dedupe_key == dedupe))
            if exists is not None:
                continue
        db.add(Notification(organization_id=organization_id, user_id=uid, project_id=project_id, text=text[:300], link=link[:200], dedupe_key=dedupe))
        created.append(uid)
    if created:
        db.flush()
        telegram.notify_users(db, created, text)
    return len(created)
