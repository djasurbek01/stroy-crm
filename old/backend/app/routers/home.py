"""Рабочий стол, общий поиск и карточка контакта с историей."""
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..biz_models import Contract
from ..crm_engine import ensure_default
from ..crm_models import Deal, DealEvent, Pipeline, Stage, Todo
from ..permissions import require
from ..deps import current_user, get_db
from ..doc_models import OPEN_STATUSES, Document
from ..fin_models import Payment
from ..models import Counterparty, Project, User
from ..permissions import can
from ..routers.analytics import _goal_out
from ..schemas import CounterpartyIn, CounterpartyOut
from ..sqlutil import contains_any

router = APIRouter(tags=["home"])


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("/home")
def home(user: User = Depends(current_user), db: Session = Depends(get_db)):
    org = user.organization_id
    ensure_default(db, org)
    today = date.today()
    month = _now().strftime("%Y-%m")
    month_start = datetime(_now().year, _now().month, 1)

    pipeline = db.scalar(select(Pipeline).where(Pipeline.organization_id == org).order_by(Pipeline.position, Pipeline.id))
    stages = db.scalars(select(Stage).where(Stage.pipeline_id == pipeline.id).order_by(Stage.position, Stage.id)).all()
    deals = db.scalars(select(Deal).where(Deal.organization_id == org, Deal.pipeline_id == pipeline.id, Deal.unsorted.is_(False))).all()
    unsorted_count = db.scalar(select(func.count()).select_from(Deal).where(Deal.organization_id == org, Deal.unsorted.is_(True)))
    kinds = {s.id: s.kind for s in stages}
    open_deals = [d for d in deals if kinds.get(d.stage_id) == "open"]
    funnel = [
        {
            "id": s.id,
            "name": s.name,
            "kind": s.kind,
            "count": sum(1 for d in deals if d.stage_id == s.id),
            "sum": float(sum((d.amount for d in deals if d.stage_id == s.id), Decimal(0))),
        }
        for s in stages
        if s.kind != "lost"
    ]

    todos = db.scalars(
        select(Todo)
        .where(Todo.organization_id == org, Todo.assignee_id == user.id, Todo.done.is_(False))
        .order_by(Todo.due_date.is_(None), Todo.due_date, Todo.id)
    ).all()

    docs = db.scalars(select(Document).where(Document.organization_id == org, Document.status.in_(OPEN_STATUSES))).all()
    my_review = [d for d in docs if d.status == "in_review" and d.assignee_id == user.id]

    payments = db.scalars(select(Payment).where(Payment.organization_id == org, Payment.pay_date >= month_start.date())).all()
    invoices = db.scalars(select(Document).where(Document.organization_id == org, Document.doc_type == "invoice", Document.amount.is_not(None))).all()
    paid_by_doc: dict[int, Decimal] = {}
    for p in db.scalars(select(Payment).where(Payment.organization_id == org, Payment.document_id.is_not(None))):
        paid_by_doc[p.document_id] = paid_by_doc.get(p.document_id, Decimal(0)) + p.amount
    unpaid = [(d, d.amount - paid_by_doc.get(d.id, Decimal(0))) for d in invoices if d.status != "rejected"]
    unpaid = [(d, left) for d, left in unpaid if left > Decimal("0.01")]

    deal_titles = {d.id: d.title for d in deals}
    recent = db.scalars(select(DealEvent).where(DealEvent.organization_id == org).order_by(DealEvent.id.desc()).limit(8)).all()

    return {
        "deals": {
            "unsorted": unsorted_count,
            "open": len(open_deals),
            "open_sum": float(sum((d.amount for d in open_deals), Decimal(0))),
            "created_month": sum(1 for d in deals if d.created_at >= month_start),
        },
        "funnel": funnel,
        "pipeline_id": pipeline.id,
        "goal": _goal_out(db, org, month),
        "tasks": {
            "overdue": sum(1 for t in todos if t.due_date and t.due_date < today),
            "today": sum(1 for t in todos if t.due_date == today),
            "total": len(todos),
            "items": [
                {"id": t.id, "title": t.title, "due_date": t.due_date.isoformat() if t.due_date else None, "overdue": t.overdue}
                for t in todos[:6]
            ],
        },
        "documents": {
            "to_approve": len(my_review),
            "in_review": sum(1 for d in docs if d.status == "in_review"),
            "overdue": sum(1 for d in docs if d.overdue),
        },
        "money": {
            "out_month": float(sum((p.amount for p in payments if p.direction == "out"), Decimal(0))),
            "in_month": float(sum((p.amount for p in payments if p.direction == "in"), Decimal(0))),
            "unpaid_count": len(unpaid),
            "unpaid_sum": float(sum((left for _, left in unpaid), Decimal(0))),
        }
        if can(user.role, "money.read")
        else None,
        "recent": [
            {
                "deal_id": e.deal_id,
                "deal": deal_titles.get(e.deal_id, ""),
                "kind": e.kind,
                "text": e.text,
                "created_at": e.created_at.isoformat(),
            }
            for e in recent
            if e.deal_id in deal_titles
        ],
    }


@router.get("/search")
def search(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    needle = q.strip().casefold()
    empty = {"deals": [], "contacts": [], "documents": [], "projects": []}
    if len(needle) < 2:
        return empty
    org = user.organization_id

    def top(model, columns, order=None):
        query = select(model).where(model.organization_id == org, contains_any(db, columns, needle))
        return db.scalars(query.order_by(order if order is not None else model.id.desc()).limit(5)).all()

    deals = top(Deal, [Deal.title, Deal.address])
    contacts = top(Counterparty, [Counterparty.name, Counterparty.inn, Counterparty.phone, Counterparty.email])
    documents = top(Document, [Document.title, Document.number])
    projects = top(Project, [Project.name, Project.address])
    return {
        "deals": [{"id": d.id, "title": d.title} for d in deals],
        "contacts": [{"id": c.id, "name": c.name, "kind": c.kind} for c in contacts],
        "documents": [{"id": d.id, "title": d.title, "project_id": d.project_id} for d in documents],
        "projects": [{"id": p.id, "name": p.name} for p in projects],
    }


@router.patch("/counterparties/{counterparty_id}", response_model=CounterpartyOut)
def patch_counterparty(
    counterparty_id: int,
    payload: dict,
    user: User = Depends(require("contacts.write")),
    db: Session = Depends(get_db),
):
    item = db.get(Counterparty, counterparty_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="counterparty_not_found")
    allowed = {"name", "kind", "inn", "phone", "email"}
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=422, detail="validation")
    merged = {"name": item.name, "kind": item.kind, "inn": item.inn, "phone": item.phone, "email": item.email, **payload}
    try:
        checked = CounterpartyIn.model_validate(merged)  # те же правила, что при создании
    except ValidationError:
        raise HTTPException(status_code=422, detail="validation")
    for field in allowed:
        setattr(item, field, getattr(checked, field))
    db.commit()
    return item


@router.get("/counterparties/{counterparty_id}/overview")
def counterparty_overview(counterparty_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.get(Counterparty, counterparty_id)
    org = user.organization_id
    if item is None or item.organization_id != org:
        raise HTTPException(status_code=404, detail="counterparty_not_found")

    stage_names = {s.id: s.name for s in db.scalars(select(Stage).where(Stage.organization_id == org))}
    project_names = {p.id: p.name for p in db.scalars(select(Project).where(Project.organization_id == org))}
    deals = db.scalars(select(Deal).where(Deal.organization_id == org, Deal.counterparty_id == item.id).order_by(Deal.id.desc())).all()
    contracts = db.scalars(select(Contract).where(Contract.organization_id == org, Contract.counterparty_id == item.id).order_by(Contract.id.desc())).all()
    documents = db.scalars(select(Document).where(Document.organization_id == org, Document.counterparty_id == item.id).order_by(Document.id.desc())).all()
    payments = db.scalars(select(Payment).where(Payment.organization_id == org, Payment.counterparty_id == item.id).order_by(Payment.pay_date.desc(), Payment.id.desc())).all()
    return {
        "counterparty": CounterpartyOut.model_validate(item).model_dump(),
        "deals": [
            {"id": d.id, "title": d.title, "amount": float(d.amount), "stage": stage_names.get(d.stage_id, ""), "project_id": d.project_id}
            for d in deals[:50]
        ],
        "contracts": [
            {"id": c.id, "title": c.title, "amount": float(c.amount), "status": c.status, "project": project_names.get(c.project_id, "")}
            for c in contracts[:50]
        ],
        "documents": [
            {"id": d.id, "title": d.title, "doc_type": d.doc_type, "status": d.status, "project_id": d.project_id}
            for d in documents[:50]
        ],
        "payments": [
            {"id": p.id, "pay_date": p.pay_date.isoformat(), "amount": float(p.amount), "direction": p.direction, "purpose": p.purpose}
            for p in payments[:50]
        ],
        "totals": {
            "deals_sum": float(sum((d.amount for d in deals), Decimal(0))),
            "contracts_sum": float(sum((c.amount for c in contracts), Decimal(0))),
            "paid_out": float(sum((p.amount for p in payments if p.direction == "out"), Decimal(0))),
            "paid_in": float(sum((p.amount for p in payments if p.direction == "in"), Decimal(0))),
        },
    }
