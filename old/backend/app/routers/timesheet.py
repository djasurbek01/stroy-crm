"""Табель: кто, когда и сколько часов работал на каком объекте, и зарплата по часовой ставке."""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..access import own_project
from ..deps import get_db
from ..hr_models import TimeEntry, Worker
from ..models import Project, User
from ..permissions import can, require

router = APIRouter(tags=["timesheet"])

MAX_HOURS_PER_DAY = Decimal(24)


class WorkerIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    position: str = Field(default="", max_length=100)
    hourly_rate: float = Field(default=0, ge=0, le=100000)


class WorkerPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    position: str | None = Field(default=None, max_length=100)
    hourly_rate: float | None = Field(default=None, ge=0, le=100000)
    active: bool | None = None


class EntryIn(BaseModel):
    worker_id: int
    project_id: int
    work_date: date
    hours: float = Field(ge=0, le=24)
    note: str = Field(default="", max_length=300)


def _worker(db: Session, user: User, worker_id: int) -> Worker:
    item = db.get(Worker, worker_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="worker_not_found")
    return item


def _worker_out(item: Worker, show_rate: bool) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "position": item.position,
        "active": item.active,
        "hourly_rate": float(item.hourly_rate) if show_rate else None,
    }


@router.get("/workers")
def list_workers(user: User = Depends(require("timesheet.read")), db: Session = Depends(get_db)):
    items = db.scalars(select(Worker).where(Worker.organization_id == user.organization_id).order_by(Worker.name)).all()
    show_rate = can(user.role, "payroll.read")
    return [_worker_out(w, show_rate) for w in items]


@router.post("/workers", status_code=201)
def create_worker(payload: WorkerIn, user: User = Depends(require("payroll.write")), db: Session = Depends(get_db)):
    item = Worker(
        organization_id=user.organization_id,
        name=payload.name.strip(),
        position=payload.position.strip(),
        hourly_rate=Decimal(str(payload.hourly_rate)),
    )
    db.add(item)
    db.commit()
    return _worker_out(item, True)


@router.patch("/workers/{worker_id}")
def patch_worker(worker_id: int, payload: WorkerPatch, user: User = Depends(require("payroll.write")), db: Session = Depends(get_db)):
    item = _worker(db, user, worker_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        item.name = data["name"].strip()
    if "position" in data:
        item.position = data["position"].strip()
    if "hourly_rate" in data and data["hourly_rate"] is not None:
        item.hourly_rate = Decimal(str(data["hourly_rate"]))
    if "active" in data and data["active"] is not None:
        item.active = data["active"]
    db.commit()
    return _worker_out(item, True)


@router.get("/timesheet")
def list_entries(
    date_from: date,
    date_to: date,
    project_id: int | None = None,
    worker_id: int | None = None,
    user: User = Depends(require("timesheet.read")),
    db: Session = Depends(get_db),
):
    if date_to < date_from or (date_to - date_from).days > 366:
        raise HTTPException(status_code=422, detail="bad_period")
    query = select(TimeEntry).where(
        TimeEntry.organization_id == user.organization_id,
        TimeEntry.work_date >= date_from,
        TimeEntry.work_date <= date_to,
    )
    if project_id is not None:
        query = query.where(TimeEntry.project_id == project_id)
    if worker_id is not None:
        query = query.where(TimeEntry.worker_id == worker_id)
    rows = db.scalars(query.order_by(TimeEntry.work_date, TimeEntry.id)).all()
    return [
        {"id": e.id, "worker_id": e.worker_id, "project_id": e.project_id, "work_date": e.work_date.isoformat(), "hours": float(e.hours), "note": e.note}
        for e in rows
    ]


@router.put("/timesheet")
def set_hours(payload: EntryIn, user: User = Depends(require("timesheet.write")), db: Session = Depends(get_db)):
    """Записывает часы человека на объекте за день. Ноль часов убирает запись."""
    worker = _worker(db, user, payload.worker_id)
    project = own_project(db, user, payload.project_id)
    if payload.work_date > date.today():
        raise HTTPException(status_code=422, detail="future_date")
    hours = Decimal(str(payload.hours))

    entry = db.scalar(
        select(TimeEntry).where(
            TimeEntry.worker_id == worker.id, TimeEntry.project_id == project.id, TimeEntry.work_date == payload.work_date
        )
    )
    other = db.scalar(
        select(func.coalesce(func.sum(TimeEntry.hours), 0)).where(
            TimeEntry.worker_id == worker.id,
            TimeEntry.work_date == payload.work_date,
            TimeEntry.id != (entry.id if entry else 0),
        )
    )
    if Decimal(str(other)) + hours > MAX_HOURS_PER_DAY:
        raise HTTPException(status_code=422, detail="day_over_24")

    day = payload.work_date.strftime("%d.%m.%Y")
    if hours == 0:
        if entry is not None:
            db.delete(entry)
            audit.log(db, user, "delete", "timesheet", entry.id, f"Табель: {worker.name}, «{project.name}», {day}: запись убрана")
            db.commit()
        return {"worker_id": worker.id, "project_id": project.id, "work_date": payload.work_date.isoformat(), "hours": 0}

    if entry is None:
        entry = TimeEntry(
            organization_id=user.organization_id,
            worker_id=worker.id,
            project_id=project.id,
            work_date=payload.work_date,
            rate=worker.hourly_rate,
            created_by=user.id,
        )
        db.add(entry)
        was = None
    else:
        was = entry.hours
    entry.hours = hours
    entry.note = payload.note.strip()
    db.flush()
    change = f"{hours} ч" if was is None else f"было {was} ч, стало {hours} ч"
    audit.log(db, user, "update" if was is not None else "create", "timesheet", entry.id, f"Табель: {worker.name}, «{project.name}», {day}: {change}")
    db.commit()
    return {"worker_id": worker.id, "project_id": project.id, "work_date": payload.work_date.isoformat(), "hours": float(hours)}


@router.get("/timesheet/summary")
def summary(month: str, user: User = Depends(require("payroll.read")), db: Session = Depends(get_db)):
    """Часы и зарплата за месяц: по людям и по объектам."""
    try:
        start = datetime.strptime(month, "%Y-%m").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="bad_month")
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    org = user.organization_id
    names = {w.id: w.name for w in db.scalars(select(Worker).where(Worker.organization_id == org))}
    projects = {p.id: p.name for p in db.scalars(select(Project).where(Project.organization_id == org))}
    entries = db.scalars(
        select(TimeEntry).where(TimeEntry.organization_id == org, TimeEntry.work_date >= start, TimeEntry.work_date < end)
    ).all()

    people: dict[int, dict] = {}
    objects: dict[int, dict] = {}
    for e in entries:
        pay = e.hours * e.rate
        person = people.setdefault(e.worker_id, {"worker_id": e.worker_id, "name": names.get(e.worker_id, ""), "hours": Decimal(0), "pay": Decimal(0), "days": set(), "by_project": defaultdict(lambda: Decimal(0))})
        person["hours"] += e.hours
        person["pay"] += pay
        person["days"].add(e.work_date)
        person["by_project"][e.project_id] += e.hours
        obj = objects.setdefault(e.project_id, {"project_id": e.project_id, "name": projects.get(e.project_id, ""), "hours": Decimal(0), "pay": Decimal(0)})
        obj["hours"] += e.hours
        obj["pay"] += pay

    workers_out = []
    for p in sorted(people.values(), key=lambda x: x["name"]):
        workers_out.append({
            "worker_id": p["worker_id"], "name": p["name"], "hours": float(p["hours"]), "pay": float(p["pay"]), "days": len(p["days"]),
            "by_project": {projects.get(pid, ""): float(h) for pid, h in p["by_project"].items()},
        })
    objects_out = [{**o, "hours": float(o["hours"]), "pay": float(o["pay"])} for o in sorted(objects.values(), key=lambda x: x["pay"], reverse=True)]
    return {
        "month": month,
        "workers": workers_out,
        "projects": objects_out,
        "total_hours": float(sum((p["hours"] for p in people.values()), Decimal(0))),
        "total_pay": float(sum((p["pay"] for p in people.values()), Decimal(0))),
    }
