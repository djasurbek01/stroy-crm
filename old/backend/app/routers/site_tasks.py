"""Общие задачи и предписания по объекту: их видят и подрядчик, и заказчик (по своей ссылке).
У задач есть ход выполнения (новая, в работе, ждёт материалов, на проверке, выполнена, возвращена), приоритет и исполнитель."""
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import notify, ratelimit
from ..access import check_user, own_project
from ..activity import log_event
from ..deps import current_user, get_db
from ..models import Project, User
from ..permissions import can, require
from ..site_models import SiteTask, WorkStage

router = APIRouter(tags=["site-tasks"])

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]  # из одних пробелов не бывает

STATUSES = ("new", "in_progress", "waiting_materials", "in_review", "done", "rejected")
PRIORITIES = ("low", "normal", "high", "critical")
PRIORITY_RANK = {"critical": 0, "high": 1, "normal": 2, "low": 3}
# откуда куда можно перевести задачу
TRANSITIONS = {
    "new": {"in_progress", "waiting_materials", "in_review", "done"},
    "in_progress": {"new", "waiting_materials", "in_review", "done"},
    "waiting_materials": {"in_progress"},
    "in_review": {"done", "rejected"},
    "rejected": {"in_progress", "in_review"},
    "done": {"in_progress"},
}
NEEDS_REASON = ("waiting_materials", "rejected")
STAFF_ROLES = ("owner", "foreman", "pm")


class TaskIn(BaseModel):
    kind: Literal["task", "order"] = "task"  # задача или предписание
    side: Literal["contractor", "customer"] = "contractor"  # кто должен сделать
    title: Title
    note: str = Field(default="", max_length=1000)
    due_date: date | None = None
    start_date: date | None = None
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    assignee_id: int | None = None
    requires_review: bool = False  # выполненное нужно принять: через статус «на проверке»
    stage_id: int | None = None


class TaskPatch(BaseModel):
    kind: Literal["task", "order"] | None = None
    side: Literal["contractor", "customer"] | None = None
    title: Title | None = None
    note: str | None = Field(default=None, max_length=1000)
    due_date: date | None = None
    start_date: date | None = None
    priority: Literal["low", "normal", "high", "critical"] | None = None
    assignee_id: int | None = None
    requires_review: bool | None = None
    stage_id: int | None = None
    done: bool | None = None


class StatusIn(BaseModel):
    status: Literal["new", "in_progress", "waiting_materials", "in_review", "done", "rejected"]
    reason: str = Field(default="", max_length=300)


class CustomerTaskIn(BaseModel):
    title: Title
    note: str = Field(default="", max_length=1000)
    author: str = Field(default="", max_length=120)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def task_out(task: SiteTask, internal: bool = False, names: dict[int, str] | None = None) -> dict:
    """internal=False: то, что видит заказчик (без внутренних номеров и хода работ). internal=True: кабинет подрядчика."""
    overdue = bool(task.due_date and task.due_date < date.today() and task.done_at is None)
    out = {
        "id": task.id,
        "kind": task.kind,
        "side": task.side,
        "source": task.source,
        "title": task.title,
        "note": task.note,
        "author": task.author,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "done": task.done_at is not None,
        "done_at": task.done_at.isoformat() if task.done_at else None,
        "overdue": overdue,
    }
    if internal:
        out.update({
            "status": task.status,
            "priority": task.priority,
            "assignee_id": task.assignee_id,
            "assignee_name": (names or {}).get(task.assignee_id, "") if task.assignee_id else "",
            "start_date": task.start_date.isoformat() if task.start_date else None,
            "reason": task.reason,
            "requires_review": task.requires_review,
            "stage_id": task.stage_id,
        })
    return out


def project_tasks(db: Session, project_id: int) -> list[SiteTask]:
    """Сначала невыполненные, по сроку; выполненные в конце."""
    items = list(db.scalars(select(SiteTask).where(SiteTask.project_id == project_id)))
    return sorted(items, key=lambda t: (t.done_at is not None, t.due_date or date.max, PRIORITY_RANK.get(t.priority, 2), t.id))


def _names(db: Session, organization_id: int) -> dict[int, str]:
    return {u.id: u.name for u in db.scalars(select(User).where(User.organization_id == organization_id))}


def _own_task(db: Session, user: User, task_id: int) -> SiteTask:
    task = db.get(SiteTask, task_id)
    if task is None or task.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="task_not_found")
    return task


def _check_stage(db: Session, project: Project, stage_id: int | None) -> None:
    if stage_id is None:
        return
    stage = db.get(WorkStage, stage_id)
    if stage is None or stage.project_id != project.id:
        raise HTTPException(status_code=404, detail="stage_not_found")


def _link(project_id: int) -> str:
    return f"#/project/{project_id}/tasks"


def _managers(db: Session, organization_id: int) -> set[int]:
    return notify.people(db, organization_id, STAFF_ROLES)


@router.get("/projects/{project_id}/site-tasks")
def list_site_tasks(project_id: int, user: User = Depends(require("sitetasks.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    names = _names(db, user.organization_id)
    return [task_out(t, internal=True, names=names) for t in project_tasks(db, project_id)]


@router.post("/projects/{project_id}/site-tasks", status_code=201)
def create_site_task(project_id: int, payload: TaskIn, user: User = Depends(require("sitetasks.write")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    check_user(db, user, payload.assignee_id)
    _check_stage(db, project, payload.stage_id)
    task = SiteTask(
        organization_id=project.organization_id, project_id=project.id, kind=payload.kind, side=payload.side, source="staff",
        title=payload.title.strip(), note=payload.note.strip(), author=user.name, due_date=payload.due_date, start_date=payload.start_date,
        priority=payload.priority, assignee_id=payload.assignee_id, requires_review=payload.requires_review, stage_id=payload.stage_id,
    )
    db.add(task)
    db.flush()
    label = "Предписание" if task.kind == "order" else "Задача"
    log_event(db, project.organization_id, project.id, "task", f"{label}: {task.title}", user.name)
    if task.assignee_id:
        notify.push(db, project.organization_id, [task.assignee_id], f"Вам назначена задача по объекту «{project.name}»: {task.title}",
                    project_id=project.id, link=_link(project.id), except_user=user.id)
    db.commit()
    return task_out(task, internal=True, names=_names(db, user.organization_id))


def _apply_status(db: Session, task: SiteTask, user: User, new: str, reason: str) -> None:
    """Переводит задачу в новый статус по правилам. Бросает 409 и 403, если нельзя."""
    if new == task.status:
        return
    if new not in TRANSITIONS.get(task.status, set()):
        raise HTTPException(status_code=409, detail="bad_transition")
    if task.status == "in_review" and new in ("done", "rejected") and not can(user.role, "tasks.review"):
        raise HTTPException(status_code=403, detail="forbidden")  # принимает или возвращает руководитель
    if new == "done" and task.requires_review and task.status != "in_review":
        raise HTTPException(status_code=409, detail="review_required")
    if new in NEEDS_REASON and not reason.strip():
        raise HTTPException(status_code=422, detail="reason_required")
    project = db.get(Project, task.project_id)
    task.status = new
    task.reason = reason.strip() if new in NEEDS_REASON else ""
    task.done_at = _now() if new == "done" else None
    shown = {"in_progress": "в работе", "waiting_materials": "ждёт материалов", "in_review": "на проверке", "done": "выполнена", "rejected": "возвращена на доработку", "new": "новая"}[new]
    log_event(db, task.organization_id, task.project_id, "task", f"Задача «{task.title}»: {shown}", user.name)  # причину не пишем: ленту видит заказчик
    link = _link(task.project_id)
    if new == "in_review":
        notify.push(db, task.organization_id, notify.people(db, task.organization_id, ("owner", "pm")), f"Задача ждёт проверки по объекту «{project.name}»: {task.title}",
                    project_id=project.id, link=link, except_user=user.id)
    elif new == "rejected":
        notify.push(db, task.organization_id, [task.assignee_id], f"Задача возвращена на доработку («{project.name}»): {task.title}. Причина: {task.reason}",
                    project_id=project.id, link=link, except_user=user.id)
    elif new == "waiting_materials":
        notify.push(db, task.organization_id, notify.people(db, task.organization_id, ("owner", "pm", "buyer")), f"Работа стоит, нужны материалы («{project.name}»): {task.title}. {task.reason}",
                    project_id=project.id, link=link, except_user=user.id)
    elif new == "done" and task.assignee_id and task.assignee_id != user.id:
        notify.push(db, task.organization_id, [task.assignee_id], f"Задача принята («{project.name}»): {task.title}", project_id=project.id, link=link)


@router.patch("/site-tasks/{task_id}")
def update_site_task(task_id: int, payload: TaskPatch, user: User = Depends(require("sitetasks.write")), db: Session = Depends(get_db)):
    task = _own_task(db, user, task_id)
    project = db.get(Project, task.project_id)
    changes = payload.model_dump(exclude_unset=True)
    done = changes.pop("done", None)
    if "assignee_id" in changes:
        check_user(db, user, changes["assignee_id"])
    if "stage_id" in changes:
        _check_stage(db, project, changes["stage_id"])
    old_assignee = task.assignee_id
    nullable = ("due_date", "start_date", "assignee_id", "stage_id")
    for key, value in changes.items():
        if value is None and key not in nullable:
            continue
        setattr(task, key, value.strip() if isinstance(value, str) else value)
    if task.assignee_id and task.assignee_id != old_assignee:
        notify.push(db, task.organization_id, [task.assignee_id], f"Вам назначена задача по объекту «{project.name}»: {task.title}",
                    project_id=project.id, link=_link(project.id), except_user=user.id)
    if done is True:
        _apply_status(db, task, user, "done", "")
    elif done is False and task.status == "done":
        _apply_status(db, task, user, "in_progress", "")
    db.commit()
    return task_out(task, internal=True, names=_names(db, user.organization_id))


@router.post("/site-tasks/{task_id}/status")
def set_task_status(task_id: int, payload: StatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Ход выполнения. Менять может исполнитель задачи и тот, кто управляет задачами. Принять или вернуть работу с проверки может только руководитель."""
    task = _own_task(db, user, task_id)
    if not (task.assignee_id == user.id or can(user.role, "sitetasks.write") or can(user.role, "tasks.review")):
        raise HTTPException(status_code=403, detail="not_your_task")
    _apply_status(db, task, user, payload.status, payload.reason)
    db.commit()
    return task_out(task, internal=True, names=_names(db, user.organization_id))


@router.delete("/site-tasks/{task_id}", status_code=204)
def delete_site_task(task_id: int, user: User = Depends(require("sitetasks.write")), db: Session = Depends(get_db)):
    from ..ops_models import InspectionRemark

    task = _own_task(db, user, task_id)
    for remark in db.scalars(select(InspectionRemark).where(InspectionRemark.task_id == task.id)):
        remark.task_id = None  # замечание остаётся в истории проверки
    db.delete(task)
    db.commit()


# --- со стороны заказчика, по ссылке ---

def _project_by_token(db: Session, token: str) -> Project:
    project = db.scalar(select(Project).where(Project.customer_token == token)) if token and len(token) <= 60 else None
    if project is None:
        raise HTTPException(status_code=404, detail="link_not_found")
    return project


@router.post("/public/customer/{token}/tasks", status_code=201)
def customer_adds_task(token: str, payload: CustomerTaskIn, request: Request, db: Session = Depends(get_db)):
    """Заказчик пишет подрядчику просьбу или вопрос. Это обычная задача для подрядчика с пометкой «от заказчика»."""
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:task", ip, 20, timedelta(hours=1))
    ratelimit.hit(db, "customer:task", ip)
    db.commit()
    project = _project_by_token(db, token)
    open_from_customer = db.scalars(select(SiteTask.id).where(SiteTask.project_id == project.id, SiteTask.source == "customer", SiteTask.done_at.is_(None))).all()
    if len(open_from_customer) >= 50:
        raise HTTPException(status_code=429, detail="too_many_open")
    who = payload.author.strip() or "Заказчик"
    task = SiteTask(
        organization_id=project.organization_id, project_id=project.id, kind="task", side="contractor", source="customer",
        title=payload.title.strip(), note=payload.note.strip(), author=who,
    )
    db.add(task)
    log_event(db, project.organization_id, project.id, "task", f"Просьба от заказчика: {task.title}", who)
    notify.push(db, project.organization_id, _managers(db, project.organization_id), f"{who} (заказчик) написал по объекту «{project.name}»: {task.title}",
                project_id=project.id, link=_link(project.id))
    db.commit()
    return task_out(task)


@router.post("/public/customer/{token}/tasks/{task_id}/done")
def customer_marks_done(token: str, task_id: int, request: Request, db: Session = Depends(get_db)):
    """Заказчик отмечает выполненной только ту задачу, которую должен сделать сам."""
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:done", ip, 60, timedelta(hours=1))
    ratelimit.hit(db, "customer:done", ip)
    db.commit()
    project = _project_by_token(db, token)
    task = db.get(SiteTask, task_id)
    if task is None or task.project_id != project.id:
        raise HTTPException(status_code=404, detail="task_not_found")
    if task.side != "customer":
        raise HTTPException(status_code=403, detail="not_customer_task")
    if task.done_at is None:
        task.done_at = _now()
        task.status = "done"
        log_event(db, task.organization_id, task.project_id, "task", f"Заказчик выполнил: {task.title}", "Заказчик")
        notify.push(db, project.organization_id, _managers(db, project.organization_id), f"Заказчик выполнил задачу по объекту «{project.name}»: {task.title}",
                    project_id=project.id, link=_link(project.id))
        db.commit()
    return task_out(task)
