"""Заявки: публичная форма (без входа), настройки ссылки, принять или отклонить заявку."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, ratelimit, telegram
from ..access import check_user
from ..crm_engine import event
from ..crm_models import Deal, Stage
from ..crm_schemas import DealDetail
from ..deps import get_db
from ..leads import create_lead, new_key, org_by_key
from ..models import Organization, User
from ..permissions import require
from .deals import _detail

router = APIRouter(tags=["leads"])


class PublicLead(BaseModel):
    name: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=50)
    email: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=2000)
    website: str = Field(default="", max_length=200)  # ловушка для ботов: люди это поле не видят


@router.post("/public/leads/{key}", status_code=202)
def public_lead(key: str, payload: PublicLead, request: Request, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "lead:ip", ip, 6, timedelta(hours=1))
    ratelimit.check(db, "lead:key", key[:60], 120, timedelta(hours=1))
    ratelimit.hit(db, "lead:ip", ip)
    ratelimit.hit(db, "lead:key", key[:60])
    db.commit()

    if payload.website.strip():  # заполнила ловушка: молча «принимаем», ничего не создавая
        return {"ok": True}
    org = org_by_key(db, key)
    if org is None:
        raise HTTPException(status_code=404, detail="lead_form_not_found")
    phone_digits = "".join(c for c in payload.phone if c.isdigit())
    if len(phone_digits) < 6 and "@" not in payload.email:
        raise HTTPException(status_code=422, detail="contact_required")
    create_lead(db, org, payload.name, payload.phone, payload.email, payload.message, "site")
    return {"ok": True}


def _org(db: Session, user: User) -> Organization:
    return db.get(Organization, user.organization_id)


def _settings(org: Organization) -> dict:
    base = config.BASE_URL
    # Полный адрес известен только если задан STROY_BASE_URL; иначе интерфейс достроит его по адресу страницы.
    form = f"{base}/lead.html?k={org.public_key}" if org.public_key and base else ""
    bot = f"https://t.me/{config.TG_BOT}?start=lead_{org.public_key}" if org.public_key and telegram.enabled() else ""
    return {
        "key": org.public_key,
        "form_path": f"/lead.html?k={org.public_key}" if org.public_key else "",
        "form_url": form,
        "iframe": f'<iframe src="{form or "/lead.html?k=" + org.public_key}" width="100%" height="460" style="border:0"></iframe>' if org.public_key else "",
        "telegram_url": bot,
    }


@router.get("/leads/settings")
def leads_settings(user: User = Depends(require("leads.manage")), db: Session = Depends(get_db)):
    org = _org(db, user)
    if not org.public_key:
        org.public_key = new_key()
        db.commit()
    return _settings(org)


@router.post("/leads/settings/rotate")
def rotate_key(user: User = Depends(require("settings.manage")), db: Session = Depends(get_db)):
    """Выдаёт новую ссылку. Старая перестаёт работать, если её кто-то выложил не туда."""
    org = _org(db, user)
    org.public_key = new_key()
    from .. import audit

    audit.log(db, user, "update", "settings", None, "Ссылка приёма заявок заменена на новую")
    db.commit()
    return _settings(org)


class AcceptIn(BaseModel):
    responsible_id: int | None = None
    stage_id: int | None = None


class RejectIn(BaseModel):
    reason: str = Field(default="", max_length=300)


def _unsorted_deal(db: Session, user: User, deal_id: int) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None or deal.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="deal_not_found")
    if not deal.unsorted:
        raise HTTPException(status_code=409, detail="not_unsorted")
    return deal


@router.post("/deals/{deal_id}/accept", response_model=DealDetail)
def accept_lead(deal_id: int, payload: AcceptIn, user: User = Depends(require("leads.manage")), db: Session = Depends(get_db)):
    deal = _unsorted_deal(db, user, deal_id)
    check_user(db, user, payload.responsible_id)
    if payload.stage_id is not None:
        stage = db.get(Stage, payload.stage_id)
        if stage is None or stage.pipeline_id != deal.pipeline_id:
            raise HTTPException(status_code=404, detail="stage_not_found")
        deal.stage_id = stage.id
    deal.unsorted = False
    deal.responsible_id = payload.responsible_id or user.id
    event(db, deal, "moved", "Заявка принята в работу", user.id)
    db.commit()
    return _detail(db, deal)


@router.post("/deals/{deal_id}/reject", status_code=204)
def reject_lead(deal_id: int, payload: RejectIn, user: User = Depends(require("leads.manage")), db: Session = Depends(get_db)):
    from datetime import datetime, timezone

    deal = _unsorted_deal(db, user, deal_id)
    lost = db.scalar(select(Stage).where(Stage.pipeline_id == deal.pipeline_id, Stage.kind == "lost").order_by(Stage.position))
    event(db, deal, "note", f"Заявка отклонена. {payload.reason}".strip(), user.id)
    if lost is not None:
        deal.stage_id = lost.id
        deal.closed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        deal.unsorted = False
    else:
        deal.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)  # нет этапа «Отказ»: уходит в корзину
    db.commit()
