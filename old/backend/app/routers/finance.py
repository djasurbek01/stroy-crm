"""Финансы объекта: договорная стоимость, график платежей заказчика, бюджет по статьям, факт и прогноз.

Как считается факт расходов (чтобы не считать одно и то же дважды):
* чеки (документы типа «чек», кроме отклонённых) по их статье;
* закупки со статусом «привезли» или «оплачено» (статья «материалы»);
* зарплата по табелю (часы на ставку, статья «работы»).
Закупки со статусом «заказано» это обязательства: они не факт, но входят в прогноз.
Банковские платежи, привязанные к объекту, показаны отдельно и в сумму не входят: часть из них оплачивает те же закупки."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import own_project
from ..biz_models import Purchase
from ..deps import get_db
from ..doc_models import Document
from ..fin_models import Payment
from ..hr_models import TimeEntry
from ..mgmt_models import BudgetLine, PaymentPlanItem
from ..models import Project, User
from ..permissions import can, require

router = APIRouter(tags=["finance"])

CATEGORIES = ("materials", "labor", "subcontract", "equipment", "transport", "other")
# статьи чеков -> статьи бюджета
EXPENSE_MAP = {
    "materials": "materials", "tools": "equipment", "equipment": "equipment", "fuel": "transport", "transport": "transport",
    "labor": "labor", "subcontract": "subcontract", "other": "other", "": "other",
}
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Money = Annotated[Decimal, Field(ge=0, le=100_000_000_000, max_digits=14, decimal_places=2)]
Positive = Annotated[Decimal, Field(gt=0, le=100_000_000_000, max_digits=14, decimal_places=2)]


class BudgetLineIn(BaseModel):
    category: Literal["materials", "labor", "subcontract", "equipment", "transport", "other"]
    planned: Money


class BudgetIn(BaseModel):
    contract_value: Money | None = None
    lines: list[BudgetLineIn] = Field(default_factory=list, max_length=6)


class PlanItemIn(BaseModel):
    title: Title
    due_date: date
    amount: Positive
    note: str = Field(default="", max_length=300)


class PlanItemPatch(BaseModel):
    title: Title | None = None
    due_date: date | None = None
    amount: Positive | None = None
    note: str | None = Field(default=None, max_length=300)


class ReceiveIn(BaseModel):
    amount: Positive
    received_on: date | None = None


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _f(value) -> float:
    return float(value or 0)


def plan_status(item: PaymentPlanItem, today: date) -> str:
    if item.received >= item.amount:
        return "paid"
    if item.due_date < today:
        return "overdue"
    if item.received > 0:
        return "partial"
    return "upcoming"


def _item_out(item: PaymentPlanItem, today: date) -> dict:
    return {
        "id": item.id, "title": item.title, "due_date": item.due_date.isoformat(), "amount": _f(item.amount),
        "received": _f(item.received), "remaining": _f(item.amount - item.received), "status": plan_status(item, today),
        "received_on": item.received_on.isoformat() if item.received_on else None, "note": item.note,
    }


def compute(db: Session, project: Project, today: date | None = None, with_items: bool = True) -> dict:
    """Все цифры по деньгам объекта. Используется и страницей финансов, и панелью руководителя."""
    today = today or _today()
    org = project.organization_id
    planned = {c: Decimal(0) for c in CATEGORIES}
    for line in db.scalars(select(BudgetLine).where(BudgetLine.project_id == project.id)):
        planned[line.category] = line.planned
    fact = {c: Decimal(0) for c in CATEGORIES}
    committed = {c: Decimal(0) for c in CATEGORIES}
    sources = {"receipts": Decimal(0), "purchases": Decimal(0), "labor": Decimal(0)}
    for doc in db.scalars(select(Document).where(Document.organization_id == org, Document.project_id == project.id, Document.doc_type == "receipt", Document.status != "rejected")):
        if doc.amount is not None:
            fact[EXPENSE_MAP.get(doc.category or "", "other")] += doc.amount
            sources["receipts"] += doc.amount
    for purchase in db.scalars(select(Purchase).where(Purchase.organization_id == org, Purchase.project_id == project.id)):
        if purchase.status in ("delivered", "paid"):
            fact["materials"] += purchase.amount
            sources["purchases"] += purchase.amount
        elif purchase.status == "ordered":
            committed["materials"] += purchase.amount
    for entry in db.scalars(select(TimeEntry).where(TimeEntry.organization_id == org, TimeEntry.project_id == project.id)):
        pay = entry.hours * entry.rate
        fact["labor"] += pay
        sources["labor"] += pay
    bank_out = Decimal(0)
    bank_in = Decimal(0)
    for pay in db.scalars(select(Payment).where(Payment.organization_id == org, Payment.project_id == project.id)):
        if pay.direction == "in":
            bank_in += pay.amount
        else:
            bank_out += pay.amount

    lines = []
    for category in CATEGORIES:
        forecast = max(planned[category], fact[category] + committed[category])
        lines.append({
            "category": category, "planned": _f(planned[category]), "fact": _f(fact[category]), "committed": _f(committed[category]),
            "forecast": _f(forecast), "over": bool(forecast > planned[category] and (planned[category] > 0 or fact[category] > 0)),
        })
    planned_total = sum(planned.values(), Decimal(0))
    fact_total = sum(fact.values(), Decimal(0))
    forecast_total = sum((Decimal(str(line["forecast"])) for line in lines), Decimal(0))

    items = list(db.scalars(select(PaymentPlanItem).where(PaymentPlanItem.project_id == project.id).order_by(PaymentPlanItem.due_date, PaymentPlanItem.id)))
    contract = project.contract_value or Decimal(0)
    received = sum((i.received for i in items), Decimal(0))
    overdue_items = [i for i in items if plan_status(i, today) == "overdue"]
    overdue_amount = sum((i.amount - i.received for i in overdue_items), Decimal(0))
    unpaid = [i for i in items if i.received < i.amount]
    nxt = unpaid[0] if unpaid else None

    margin_planned = contract - planned_total if contract else None
    margin_forecast = contract - forecast_total if contract else None
    alerts: list[str] = []
    if planned_total > 0 and forecast_total > planned_total:
        alerts.append(f"Прогноз расходов превышает бюджет на {forecast_total - planned_total:,.0f} ₽".replace(",", " "))
    for line in lines:
        if line["over"] and line["planned"] > 0:
            alerts.append(f"Статья «{line['category']}» вышла за бюджет")
    if overdue_items:
        alerts.append(f"Просрочены платежи заказчика: {overdue_amount:,.0f} ₽".replace(",", " "))
    if margin_forecast is not None and margin_forecast < 0:
        alerts.append("Прогнозируемый результат объекта отрицательный")

    out = {
        "project": {"id": project.id, "name": project.name, "contract_value": _f(contract)},
        "revenue": {
            "contract_value": _f(contract), "received": _f(received), "receivable": _f(contract - received),
            "overdue_amount": _f(overdue_amount), "overdue_count": len(overdue_items),
            "scheduled_total": _f(sum((i.amount for i in items), Decimal(0))),
            "next_payment": _item_out(nxt, today) if nxt else None,
            "bank_in": _f(bank_in),
        },
        "budget": {
            "planned_total": _f(planned_total), "fact_total": _f(fact_total), "forecast_total": _f(forecast_total),
            "remaining": _f(max(planned_total - fact_total, Decimal(0))), "deviation": _f(forecast_total - planned_total),
            "used_percent": round(float(fact_total / planned_total * 100)) if planned_total > 0 else None,
            "over_budget": bool(planned_total > 0 and forecast_total > planned_total), "lines": lines,
        },
        "result": {
            "planned_margin": _f(margin_planned) if margin_planned is not None else None,
            "forecast_margin": _f(margin_forecast) if margin_forecast is not None else None,
            "forecast_margin_percent": round(float(margin_forecast / contract * 100), 1) if margin_forecast is not None and contract else None,
        },
        "sources": {"receipts": _f(sources["receipts"]), "purchases": _f(sources["purchases"]), "labor": _f(sources["labor"]), "bank_out": _f(bank_out)},
        "alerts": alerts,
    }
    if with_items:
        out["plan"] = [_item_out(i, today) for i in items]
    return out


@router.get("/projects/{project_id}/finance")
def project_finance(project_id: int, user: User = Depends(require("finance.read")), db: Session = Depends(get_db)):
    """Деньги объекта: что получено и ожидается, бюджет, факт, прогноз и предупреждения."""
    return compute(db, own_project(db, user, project_id))


@router.put("/projects/{project_id}/budget")
def set_budget(project_id: int, payload: BudgetIn, user: User = Depends(require("budget.write")), db: Session = Depends(get_db)):
    """Задать договорную стоимость и плановые расходы по статьям. Статьи, которых нет в запросе, удаляются."""
    project = own_project(db, user, project_id)
    categories = [line.category for line in payload.lines]
    if len(set(categories)) != len(categories):
        raise HTTPException(status_code=422, detail="duplicate_category")
    if payload.contract_value is not None:
        project.contract_value = payload.contract_value
    existing = {b.category: b for b in db.scalars(select(BudgetLine).where(BudgetLine.project_id == project.id))}
    for category, row in existing.items():
        if category not in categories:
            db.delete(row)
    for line in payload.lines:
        if line.category in existing:
            existing[line.category].planned = line.planned
        else:
            db.add(BudgetLine(organization_id=project.organization_id, project_id=project.id, category=line.category, planned=line.planned))
    db.commit()
    return compute(db, project) if can(user.role, "finance.read") else {"ok": True}


def _own_item(db: Session, user: User, item_id: int) -> PaymentPlanItem:
    item = db.get(PaymentPlanItem, item_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="plan_item_not_found")
    return item


@router.post("/projects/{project_id}/plan-items", status_code=201)
def add_plan_item(project_id: int, payload: PlanItemIn, user: User = Depends(require("budget.write")), db: Session = Depends(get_db)):
    """Платёж заказчика по графику из договора."""
    project = own_project(db, user, project_id)
    item = PaymentPlanItem(organization_id=project.organization_id, project_id=project.id, title=payload.title, due_date=payload.due_date, amount=payload.amount, note=payload.note.strip())
    db.add(item)
    db.commit()
    return _item_out(item, _today())


@router.patch("/plan-items/{item_id}")
def update_plan_item(item_id: int, payload: PlanItemPatch, user: User = Depends(require("budget.write")), db: Session = Depends(get_db)):
    item = _own_item(db, user, item_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("amount") is not None and changes["amount"] < item.received:
        raise HTTPException(status_code=422, detail="amount_below_received")
    for key, value in changes.items():
        if value is not None:
            setattr(item, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    return _item_out(item, _today())


@router.delete("/plan-items/{item_id}", status_code=204)
def delete_plan_item(item_id: int, user: User = Depends(require("budget.write")), db: Session = Depends(get_db)):
    item = _own_item(db, user, item_id)
    if item.received > 0:
        raise HTTPException(status_code=409, detail="plan_item_paid")  # поступившие деньги из учёта не пропадают
    db.delete(item)
    db.commit()


@router.post("/plan-items/{item_id}/receive")
def receive_payment(item_id: int, payload: ReceiveIn, user: User = Depends(require("finance.write")), db: Session = Depends(get_db)):
    """Записать поступление от заказчика по платежу графика."""
    item = _own_item(db, user, item_id)
    if payload.amount > item.amount - item.received:
        raise HTTPException(status_code=422, detail="over_received")
    item.received += payload.amount
    item.received_on = payload.received_on or _today()
    db.commit()  # в ленту событий (её видит заказчик) деньги не пишем
    return _item_out(item, _today())
