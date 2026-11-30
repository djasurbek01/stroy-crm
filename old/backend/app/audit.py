"""Журнал действий.

Пишется автоматически: слушатель сессии замечает создание, изменение, удаление и восстановление
отслеживаемых записей и добавляет событие в ту же транзакцию. Нет действия, нет и записи, и наоборот.
Кто это сделал, берётся из session.info["actor"] (его ставит current_user).
"""
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from .biz_models import Contract, Purchase
from .crm_models import Deal, Pipeline, Stage
from .doc_models import Document
from .fin_models import Payment
from .hr_models import Worker
from .models import Counterparty, Project, User
from .sec_models import AuditEvent

# модель: (название сущности, поле с названием, как называть по-русски, писать ли создание)
TRACKED = {
    Deal: ("deal", "title", "Сделка", True),
    Document: ("document", "title", "Документ", True),
    Contract: ("contract", "title", "Договор", True),
    Purchase: ("purchase", "item", "Закупка", True),
    Counterparty: ("contact", "name", "Контакт", True),
    Project: ("project", "name", "Объект", True),
    Payment: ("payment", "party_name", "Платёж", False),  # пачку из выписки пишет одна запись импорта
    Pipeline: ("pipeline", "name", "Воронка", True),
    Stage: ("stage", "name", "Этап", True),
    Worker: ("worker", "name", "Сотрудник на объектах", True),
}

FIELD_NAMES = {
    "title": "название", "name": "название", "item": "позиция", "amount": "сумма", "status": "статус",
    "stage_id": "этап", "responsible_id": "ответственный", "counterparty_id": "контрагент",
    "assignee_id": "исполнитель", "due_date": "срок", "address": "адрес", "number": "номер",
    "quantity": "количество", "unit": "единица", "kind": "тип", "inn": "ИНН", "phone": "телефон",
    "email": "почта", "project_id": "объект", "document_id": "счёт", "contract_id": "договор",
    "match": "способ привязки", "doc_type": "тип", "version": "версия", "start_date": "начало",
    "end_date": "окончание", "direction": "направление", "position": "порядок", "plan": "пакет",
    "hourly_rate": "ставка в час", "position": "должность", "active": "работает",
}
IGNORED = {"created_at", "deleted_at", "closed_at", "id", "organization_id", "token_version", "position"}


def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def changes_of(obj) -> dict:
    """{поле: [было, стало]} для реально изменившихся колонок."""
    result = {}
    for attr in sa_inspect(obj).mapper.column_attrs:
        if attr.key in IGNORED:
            continue
        history = sa_inspect(obj).attrs[attr.key].history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        if _plain(old) != _plain(new):
            result[attr.key] = [_plain(old), _plain(new)]
    return result


def log(db: Session, user: User | None, action: str, entity: str, entity_id: int | None, summary: str,
        organization_id: int | None = None, **details) -> None:
    """Ручная запись для действий, которых нет в TRACKED (выписка, выгрузка, настройки)."""
    org = organization_id if organization_id is not None else (user.organization_id if user else None)
    if org is None:
        return
    db.add(
        AuditEvent(
            organization_id=org,
            user_id=user.id if user else None,
            action=action,
            entity=entity,
            entity_id=entity_id,
            summary=summary[:500],
            details={k: v for k, v in details.items() if v is not None},
        )
    )


@contextmanager
def paused(db: Session):
    """Служебные действия (воронка по умолчанию, демо-данные) в журнал не пишутся."""
    previous = db.info.get("audit_off", False)
    db.info["audit_off"] = True
    try:
        yield
    finally:
        db.info["audit_off"] = previous


def _title(obj, field: str) -> str:
    value = getattr(obj, field, "") or ""
    if obj.__class__ is Payment:
        value = f"{value or 'без названия'}, {float(obj.amount):,.2f} ₽".replace(",", " ")
    return str(value)[:120]


@event.listens_for(Session, "before_flush")
def _record(session: Session, _ctx, _instances):
    if session.info.get("audit_off"):
        return
    actor = session.info.get("actor")
    user_id = actor[0] if actor else None
    pending = session.info.setdefault("_audit_pending", [])

    def add(obj, action, summary, details):
        spec = TRACKED[type(obj)]
        event_row = AuditEvent(
            organization_id=obj.organization_id,
            user_id=user_id,
            action=action,
            entity=spec[0],
            entity_id=getattr(obj, "id", None),
            summary=summary[:500],
            details=details,
        )
        session.add(event_row)
        if event_row.entity_id is None:
            pending.append((event_row, obj))

    for obj in list(session.new):
        spec = TRACKED.get(type(obj))
        if spec and spec[3] and getattr(obj, "organization_id", None) is not None:
            add(obj, "create", f"{spec[2]} «{_title(obj, spec[1])}» создан(а)", {})

    for obj in list(session.dirty):
        spec = TRACKED.get(type(obj))
        if not spec or not session.is_modified(obj) or getattr(obj, "organization_id", None) is None:
            continue
        title = _title(obj, spec[1])
        deleted = sa_inspect(obj).attrs.deleted_at.history if hasattr(obj, "deleted_at") else None
        if deleted is not None and deleted.has_changes():
            was_deleted = bool(deleted.deleted and deleted.deleted[0])
            now_deleted = bool(deleted.added and deleted.added[0])
            if now_deleted and not was_deleted:
                add(obj, "delete", f"{spec[2]} «{title}» удалён(а) в корзину", {})
                continue
            if was_deleted and not now_deleted:
                add(obj, "restore", f"{spec[2]} «{title}» восстановлен(а) из корзины", {})
                continue
        diff = changes_of(obj)
        if diff:
            names = ", ".join(FIELD_NAMES.get(k, k) for k in diff)
            add(obj, "update", f"{spec[2]} «{title}»: изменено: {names}", {"changes": diff})

    for obj in list(session.deleted):
        spec = TRACKED.get(type(obj))
        if spec and getattr(obj, "organization_id", None) is not None:
            add(obj, "delete", f"{spec[2]} «{_title(obj, spec[1])}» удалён(а) навсегда", {})


@event.listens_for(Session, "after_flush_postexec")
def _fill_ids(session: Session, _ctx):
    """У только что созданных записей id появляется после вставки: дописываем его в событие.

    Именно postexec: изменения, сделанные в обычном after_flush, сессия отбрасывает."""
    for event_row, obj in session.info.pop("_audit_pending", []):
        event_row.entity_id = obj.id
