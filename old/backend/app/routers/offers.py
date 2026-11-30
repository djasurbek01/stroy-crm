"""Расчёт стоимости и коммерческое предложение (КП): позиции в сделке, ссылка для клиента, «Принимаю»."""
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit, leads, ratelimit, telegram
from ..crm_engine import event
from ..crm_models import Deal, DealItem
from ..crm_schemas import DealDetail, OfferIn
from ..deps import get_db
from ..models import Counterparty, Organization, User
from ..permissions import require
from .deals import _detail

router = APIRouter(tags=["offers"])


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _own_deal(db: Session, user: User, deal_id: int) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None or deal.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="deal_not_found")
    return deal


def _items(db: Session, deal_id: int) -> list[DealItem]:
    return list(db.scalars(select(DealItem).where(DealItem.deal_id == deal_id).order_by(DealItem.position, DealItem.id)))


@router.put("/deals/{deal_id}/offer", response_model=DealDetail)
def save_offer(deal_id: int, payload: OfferIn, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    """Заменяет позиции расчёта. Если позиции есть, бюджет сделки становится их суммой."""
    deal = _own_deal(db, user, deal_id)
    old_total = sum((i.quantity * i.price for i in _items(db, deal.id)), Decimal(0))
    db.execute(delete(DealItem).where(DealItem.deal_id == deal.id))
    total = Decimal(0)
    for position, item in enumerate(payload.items):
        quantity, price = Decimal(str(item.quantity)), Decimal(str(item.price))
        db.add(DealItem(organization_id=deal.organization_id, deal_id=deal.id, position=position, title=item.title, quantity=quantity, unit=item.unit.strip(), price=price))
        total += quantity * price
    deal.offer_note = payload.note.strip()
    deal.offer_valid_until = payload.valid_until
    if payload.items:
        deal.amount = total.quantize(Decimal("0.01"))
    if total != old_total:
        event(db, deal, "note", f"Расчёт стоимости изменён: {float(old_total):,.0f} → {float(total):,.0f} ₽".replace(",", " "), user.id)
    db.commit()
    return _detail(db, deal)


@router.post("/deals/{deal_id}/offer/share")
def share_offer(deal_id: int, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    deal = _own_deal(db, user, deal_id)
    if not _items(db, deal.id):
        raise HTTPException(status_code=409, detail="offer_is_empty")
    if not deal.offer_token:
        deal.offer_token = secrets.token_urlsafe(18)
        event(db, deal, "note", "Ссылка на коммерческое предложение создана", user.id)
        db.commit()
    return {"token": deal.offer_token, "path": f"/offer.html?t={deal.offer_token}", "url": f"{leads.config.BASE_URL}/offer.html?t={deal.offer_token}" if leads.config.BASE_URL else ""}


@router.post("/deals/{deal_id}/offer/unshare", status_code=204)
def unshare_offer(deal_id: int, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    deal = _own_deal(db, user, deal_id)
    if deal.offer_token:
        deal.offer_token = None
        event(db, deal, "note", "Ссылка на коммерческое предложение отключена", user.id)
        db.commit()


# --- публичная часть: клиент по ссылке ---

def _public_deal(db: Session, token: str) -> Deal:
    if not token or len(token) > 60:
        raise HTTPException(status_code=404, detail="offer_not_found")
    deal = db.scalar(select(Deal).where(Deal.offer_token == token))
    if deal is None:
        raise HTTPException(status_code=404, detail="offer_not_found")
    return deal


@router.get("/public/offers/{token}")
def public_offer(token: str, request: Request, db: Session = Depends(get_db)):
    ratelimit.check(db, "offer:ip", ratelimit.client_ip(request), 120, timedelta(hours=1))
    ratelimit.hit(db, "offer:ip", ratelimit.client_ip(request))
    db.commit()
    deal = _public_deal(db, token)
    org = db.get(Organization, deal.organization_id)
    party = db.get(Counterparty, deal.counterparty_id) if deal.counterparty_id else None
    items = _items(db, deal.id)
    total = sum((i.quantity * i.price for i in items), Decimal(0))
    return {
        "company": {"name": org.name, "phone": org.phone, "email": org.email, "details": org.details},
        "title": deal.title,
        "address": deal.address,
        "client": party.name if party else "",
        "date": (deal.created_at or _now()).date().isoformat(),
        "valid_until": deal.offer_valid_until.isoformat() if deal.offer_valid_until else None,
        "expired": bool(deal.offer_valid_until and deal.offer_valid_until < date.today()),
        "note": deal.offer_note or "",
        "items": [
            {"title": i.title, "quantity": float(i.quantity), "unit": i.unit, "price": float(i.price), "total": float(i.quantity * i.price)}
            for i in items
        ],
        "total": float(total),
        "accepted_at": deal.offer_accepted_at.isoformat() if deal.offer_accepted_at else None,
    }


class AcceptOffer(BaseModel):
    name: str = Field(default="", max_length=120)
    comment: str = Field(default="", max_length=1000)


@router.post("/public/offers/{token}/accept")
def accept_offer(token: str, payload: AcceptOffer, request: Request, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "offer:accept", ip, 10, timedelta(hours=1))
    ratelimit.hit(db, "offer:accept", ip)
    db.commit()
    deal = _public_deal(db, token)
    if deal.offer_valid_until and deal.offer_valid_until < date.today():
        raise HTTPException(status_code=409, detail="offer_expired")
    if deal.offer_accepted_at is not None:
        return {"ok": True, "accepted_at": deal.offer_accepted_at.isoformat(), "already": True}
    deal.offer_accepted_at = _now()
    who = payload.name.strip() or "Клиент"
    comment = f" Комментарий: {payload.comment.strip()}" if payload.comment.strip() else ""
    event(db, deal, "note", f"{who} принял(а) коммерческое предложение по ссылке.{comment}")
    people = db.scalars(select(User.id).where(User.organization_id == deal.organization_id, User.role.in_(("owner", "manager")))).all()
    telegram.notify_users(db, set(people) | ({deal.responsible_id} if deal.responsible_id else set()), f"Клиент принял предложение: {deal.title}")
    audit.log(db, None, "update", "deal", deal.id, f"Клиент принял коммерческое предложение «{deal.title}»", organization_id=deal.organization_id)
    db.commit()
    return {"ok": True, "accepted_at": deal.offer_accepted_at.isoformat(), "already": False}


# --- реквизиты компании для шапки КП ---

class CompanyIn(BaseModel):
    phone: str = Field(default="", max_length=50)
    email: str = Field(default="", max_length=200)
    details: str = Field(default="", max_length=2000)


@router.get("/company")
def get_company(user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    org = db.get(Organization, user.organization_id)
    return {"name": org.name, "phone": org.phone, "email": org.email, "details": org.details}


@router.put("/company")
def set_company(payload: CompanyIn, user: User = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    org = db.get(Organization, user.organization_id)
    org.phone, org.email, org.details = payload.phone.strip(), payload.email.strip(), payload.details.strip()
    audit.log(db, user, "update", "settings", None, "Изменены реквизиты компании для коммерческих предложений")
    db.commit()
    return {"name": org.name, "phone": org.phone, "email": org.email, "details": org.details}
