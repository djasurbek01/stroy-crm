"""Удаление в корзину, восстановление и журнал действий."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..biz_models import Contract, Purchase
from ..crm_models import Deal
from ..deps import current_user, get_db
from ..doc_models import Document
from ..fin_models import Payment
from ..models import Counterparty, User
from ..permissions import can, require
from ..sec_models import AuditEvent
from ..sqlutil import Paging

router = APIRouter(tags=["lifecycle"])

ALL = {"include_deleted": True}

# сущность в адресе -> (модель, право на удаление, поле названия)
ENTITIES = {
    "deals": (Deal, "deals.write", "title", "Сделка"),
    "documents": (Document, "documents.write", "title", "Документ"),
    "contracts": (Contract, "contracts.write", "title", "Договор"),
    "purchases": (Purchase, "purchases.write", "item", "Закупка"),
    "contacts": (Counterparty, "contacts.write", "name", "Контакт"),
}
TRASH_NAMES = {
    "deals": "deal", "documents": "document", "contracts": "contract", "purchases": "purchase", "contacts": "contact",
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _soft_delete(kind: str, item_id: int, user: User, db: Session) -> None:
    model, cap, _field, _ru = ENTITIES[kind]
    if not can(user.role, cap):
        raise HTTPException(status_code=403, detail="forbidden")
    item = db.get(model, item_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail=f"{TRASH_NAMES[kind]}_not_found")
    if model is Document:
        if user.role != "owner" and item.created_by != user.id:
            raise HTTPException(status_code=403, detail="forbidden")  # чужие документы удаляет только владелец
        linked = db.scalar(select(Payment.id).where(Payment.document_id == item.id).limit(1))
        if linked is not None:
            raise HTTPException(status_code=409, detail="document_has_payments")
    item.deleted_at = _now()
    db.commit()


@router.delete("/deals/{item_id}", status_code=204)
def delete_deal(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _soft_delete("deals", item_id, user, db)


@router.delete("/documents/{item_id}", status_code=204)
def delete_document(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _soft_delete("documents", item_id, user, db)


@router.delete("/contracts/{item_id}", status_code=204)
def delete_contract(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _soft_delete("contracts", item_id, user, db)


@router.delete("/purchases/{item_id}", status_code=204)
def delete_purchase(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _soft_delete("purchases", item_id, user, db)


@router.delete("/counterparties/{item_id}", status_code=204)
def delete_counterparty(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _soft_delete("contacts", item_id, user, db)


@router.get("/trash")
def trash(user: User = Depends(require("trash.manage")), db: Session = Depends(get_db)):
    items = []
    for kind, (model, _cap, field, ru) in ENTITIES.items():
        rows = db.scalars(
            select(model)
            .where(model.organization_id == user.organization_id, model.deleted_at.is_not(None))
            .execution_options(**ALL)
            .order_by(model.deleted_at.desc())
        ).all()
        for row in rows:
            items.append(
                {"entity": kind, "kind": ru, "id": row.id, "title": str(getattr(row, field) or ""), "deleted_at": row.deleted_at.isoformat()}
            )
    items.sort(key=lambda x: x["deleted_at"], reverse=True)
    return items


@router.post("/trash/{kind}/{item_id}/restore", status_code=204)
def restore(kind: str, item_id: int, user: User = Depends(require("trash.manage")), db: Session = Depends(get_db)):
    if kind not in ENTITIES:
        raise HTTPException(status_code=404, detail="unknown_entity")
    model = ENTITIES[kind][0]
    item = db.get(model, item_id, execution_options=ALL)
    if item is None or item.organization_id != user.organization_id or item.deleted_at is None:
        raise HTTPException(status_code=404, detail="not_in_trash")
    item.deleted_at = None
    db.commit()


@router.get("/audit")
def audit_list(
    entity: str | None = None,
    entity_id: int | None = None,
    user_id: int | None = None,
    action: str | None = None,
    paging: Paging = Depends(),
    user: User = Depends(require("audit.read")),
    db: Session = Depends(get_db),
):
    query = select(AuditEvent).where(AuditEvent.organization_id == user.organization_id)
    if entity:
        query = query.where(AuditEvent.entity == entity)
    if entity_id is not None:
        query = query.where(AuditEvent.entity_id == entity_id)
    if user_id is not None:
        query = query.where(AuditEvent.user_id == user_id)
    if action:
        query = query.where(AuditEvent.action == action)
    rows = db.scalars(paging.apply(db, query.order_by(AuditEvent.id.desc()))).all()
    names = {u.id: u.name for u in db.scalars(select(User).where(User.organization_id == user.organization_id))}
    return [
        {
            "id": r.id,
            "created_at": r.created_at.isoformat(),
            "user": names.get(r.user_id, ""),
            "user_id": r.user_id,
            "action": r.action,
            "entity": r.entity,
            "entity_id": r.entity_id,
            "summary": r.summary,
            "details": r.details,
        }
        for r in rows
    ]
