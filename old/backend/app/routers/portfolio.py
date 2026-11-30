"""Панель руководителя: все объекты компании на одном экране с главными показателями и проблемами.
Деньги в ответе есть только у тех, у кого есть право смотреть финансы."""
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..biz_models import Purchase
from ..deps import get_db
from ..crm_models import Deal
from ..mgmt_models import Material, MaterialRequest
from ..models import Counterparty, Project, User
from ..ops_models import Inspection, InspectionRemark
from ..permissions import can, require
from ..site_models import SiteTask, WorkStage
from . import finance
from .materials import OPEN_REQUEST, stock_levels
from .stages import _context, _summary, overall_percent

router = APIRouter(tags=["portfolio"])

ACTIVE = ("planning", "in_progress")


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _customers(db: Session, organization_id: int) -> dict[int, str]:
    """Заказчик объекта: контрагент сделки, из которой объект создан."""
    names = {c.id: c.name for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == organization_id))}
    out: dict[int, str] = {}
    for deal in db.scalars(select(Deal).where(Deal.organization_id == organization_id, Deal.project_id.is_not(None))):
        if deal.counterparty_id in names:
            out[deal.project_id] = names[deal.counterparty_id]
    return out


def _open_tasks(db: Session, project_id: int) -> list[SiteTask]:
    return list(db.scalars(select(SiteTask).where(SiteTask.project_id == project_id, SiteTask.done_at.is_(None))))


def project_row(db: Session, project: Project, today: date, customers: dict[int, str], names: dict[int, str], show_money: bool) -> dict:
    ctx = _context(db, project.id)
    stages: list[WorkStage] = ctx["stages"]
    summary = _summary(ctx)
    progress = overall_percent(stages)
    current = next((s for s in stages if s.percent < 100), None)
    overdue_stages = [s for s in stages if s.end_date and s.end_date < today and s.percent < 100]
    tasks = _open_tasks(db, project.id)
    overdue_tasks = [t for t in tasks if t.due_date and t.due_date < today]
    in_review = [t for t in tasks if t.status == "in_review"]
    open_remarks = 0
    for remark in db.scalars(select(InspectionRemark).join(Inspection, Inspection.id == InspectionRemark.inspection_id).where(Inspection.project_id == project.id, Inspection.status == "failed")):
        task = db.get(SiteTask, remark.task_id) if remark.task_id else None
        if task is not None and task.status != "done":
            open_remarks += 1
    waiting_inspection = db.scalar(select(Inspection.id).where(Inspection.project_id == project.id, Inspection.status == "requested").limit(1)) is not None

    problems: list[str] = []
    for stage in overdue_stages[:3]:
        problems.append(f"Отстаёт этап «{stage.name}» на {(today - stage.end_date).days} дн." + (f" ({stage.delay_reason})" if stage.delay_reason else ", причина не указана"))
    if overdue_tasks:
        problems.append(f"Просрочено задач: {len(overdue_tasks)}")
    if open_remarks:
        problems.append(f"Не устранены замечания приёмки: {open_remarks}")
    if waiting_inspection:
        problems.append("Этап ждёт приёмки")

    row = {
        "id": project.id, "name": project.name, "address": project.address, "status": project.status,
        "customer": customers.get(project.id, ""),
        "manager": names.get(project.manager_id, ""), "foreman": names.get(project.foreman_id, ""),
        "current_stage": current.name if current else ("Все этапы завершены" if stages else ""),
        "progress": progress, "planned_end": summary["planned_end"], "forecast_end": summary["forecast_end"], "deviation_days": summary["deviation_days"],
        "overdue_stages": len(overdue_stages), "open_tasks": len(tasks), "overdue_tasks": len(overdue_tasks), "tasks_in_review": len(in_review),
        "open_remarks": open_remarks, "waiting_inspection": waiting_inspection, "finance": None,
    }
    if show_money:
        money = finance.compute(db, project, today, with_items=False)
        row["finance"] = {
            "contract_value": money["revenue"]["contract_value"], "received": money["revenue"]["received"], "receivable": money["revenue"]["receivable"],
            "overdue_amount": money["revenue"]["overdue_amount"], "budget_total": money["budget"]["planned_total"], "fact_total": money["budget"]["fact_total"],
            "forecast_total": money["budget"]["forecast_total"], "used_percent": money["budget"]["used_percent"], "forecast_margin": money["result"]["forecast_margin"],
            "forecast_margin_percent": money["result"]["forecast_margin_percent"], "over_budget": money["budget"]["over_budget"],
        }
        problems += money["alerts"]
    row["problems"] = problems
    row["attention"] = len(problems)
    row["is_overdue"] = bool(overdue_stages or (summary["deviation_days"] or 0) > 0)
    return row


@router.get("/portfolio")
def portfolio(user: User = Depends(require("portfolio.read")), db: Session = Depends(get_db)):
    """Все объекты: этап, готовность, сроки с прогнозом, проблемы, деньги. Объекты с проблемами сверху."""
    org = user.organization_id
    today = _today()
    show_money = can(user.role, "finance.read")
    customers = _customers(db, org)
    names = {u.id: u.name for u in db.scalars(select(User).where(User.organization_id == org))}
    projects = list(db.scalars(select(Project).where(Project.organization_id == org).order_by(Project.id)))
    rows = [project_row(db, p, today, customers, names, show_money) for p in projects]
    rows.sort(key=lambda r: (-r["attention"], r["name"]))

    open_tasks = [t for t in db.scalars(select(SiteTask).where(SiteTask.organization_id == org, SiteTask.done_at.is_(None)))]
    purchases = [p for p in db.scalars(select(Purchase).where(Purchase.organization_id == org)) if p.status != "paid"]
    requests_open = db.scalars(select(MaterialRequest).where(MaterialRequest.organization_id == org, MaterialRequest.status.in_(OPEN_REQUEST))).all()
    levels = stock_levels(db, org)
    low_stock = sum(1 for m in db.scalars(select(Material).where(Material.organization_id == org, Material.active.is_(True))) if m.min_stock > 0 and levels[m.id]["stock"] < m.min_stock)
    active = [r for r in rows if r["status"] in ACTIVE]
    kpi = {
        "projects_total": len(rows),
        "projects_active": len(active),
        "projects_finishing": sum(1 for r in active if r["progress"] >= 90),
        "projects_overdue": sum(1 for r in active if r["is_overdue"]),
        "tasks_today": sum(1 for t in open_tasks if t.due_date == today),
        "tasks_overdue": sum(1 for t in open_tasks if t.due_date and t.due_date < today),
        "tasks_in_review": sum(1 for t in open_tasks if t.status == "in_review"),
        "purchases_open": len(purchases),
        "requests_open": len(requests_open),
        "low_stock": low_stock,
        "money": None,
    }
    if show_money:
        money = [r["finance"] for r in rows if r["finance"]]
        kpi["money"] = {
            "contracts_total": round(sum(m["contract_value"] for m in money), 2),
            "received": round(sum(m["received"] for m in money), 2),
            "expected": round(sum(m["receivable"] for m in money), 2),
            "overdue": round(sum(m["overdue_amount"] for m in money), 2),
            "expenses": round(sum(m["fact_total"] for m in money), 2),
            "forecast_expenses": round(sum(m["forecast_total"] for m in money), 2),
            "purchases_open_amount": round(float(sum((p.amount for p in purchases), Decimal(0))), 2),
        }
    return {"kpi": kpi, "projects": rows}


@router.get("/portfolio/workload")
def workload(user: User = Depends(require("portfolio.read")), db: Session = Depends(get_db)):
    """Нагрузка сотрудников: сколько у каждого открытых и просроченных задач и на скольких объектах он занят."""
    org = user.organization_id
    today = _today()
    people = {u.id: u for u in db.scalars(select(User).where(User.organization_id == org))}
    rows = {uid: {"user_id": uid, "name": u.name, "role": u.role, "open_tasks": 0, "overdue_tasks": 0, "in_review": 0, "projects": set()} for uid, u in people.items()}
    for task in db.scalars(select(SiteTask).where(SiteTask.organization_id == org, SiteTask.done_at.is_(None), SiteTask.assignee_id.is_not(None))):
        row = rows.get(task.assignee_id)
        if row is None:
            continue
        row["open_tasks"] += 1
        row["overdue_tasks"] += 1 if task.due_date and task.due_date < today else 0
        row["in_review"] += 1 if task.status == "in_review" else 0
        row["projects"].add(task.project_id)
    for project in db.scalars(select(Project).where(Project.organization_id == org, Project.status.in_(ACTIVE))):
        for uid in (project.manager_id, project.foreman_id):
            if uid in rows:
                rows[uid]["projects"].add(project.id)
    out = []
    for row in rows.values():
        row["projects"] = len(row["projects"])
        out.append(row)
    return sorted(out, key=lambda r: (-r["overdue_tasks"], -r["open_tasks"], r["name"]))
