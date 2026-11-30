"""График работ: этапы объекта, готовность, сроки с прогнозом и ссылка, по которой заказчик видит ход стройки."""
import math
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, ratelimit
from ..access import check_user, own_project
from ..activity import event_out, log_event
from ..deps import get_db
from ..models import Organization, Project, User
from ..ops_models import Inspection
from ..permissions import require
from ..site_models import ProjectDoc, SiteReport, SiteTask, WorkStage
from .projdocs import doc_out
from .reports import project_reports, report_out
from .site_extras import public_camera, recent_events
from .site_tasks import project_tasks, task_out

router = APIRouter(tags=["stages"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

# Типовой дом: название и длительность в днях, этапы идут один за другим.
HOUSE_TEMPLATE = [
    ("Фундамент", 21),
    ("Стены и перекрытия", 35),
    ("Кровля", 14),
    ("Окна и двери", 7),
    ("Инженерные сети", 21),
    ("Отделка", 28),
]


class StageIn(BaseModel):
    name: Name
    start_date: date | None = None
    end_date: date | None = None
    percent: int = Field(default=0, ge=0, le=100)
    note: str = Field(default="", max_length=500)
    depends_on_id: int | None = None
    responsible_id: int | None = None
    delay_reason: str = Field(default="", max_length=300)


class StagePatch(BaseModel):
    name: Name | None = None
    start_date: date | None = None
    end_date: date | None = None
    percent: int | None = Field(default=None, ge=0, le=100)
    note: str | None = Field(default=None, max_length=500)
    depends_on_id: int | None = None
    responsible_id: int | None = None
    delay_reason: str | None = Field(default=None, max_length=300)


class ShiftIn(BaseModel):
    days: int = Field(ge=-365, le=365)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _status(stage: WorkStage) -> str:
    if stage.percent >= 100:
        return "done"
    if stage.percent > 0:
        return "in_progress"
    return "not_started"


def _duration(stage: WorkStage) -> int:
    """Длительность этапа в днях (включая оба конца). Без дат считаем один день."""
    if stage.start_date and stage.end_date:
        return max((stage.end_date - stage.start_date).days + 1, 1)
    return 1


def overall_percent(stages: list[WorkStage]) -> int:
    """Готовность объекта с учётом объёма этапов: длинный этап весит больше короткого.
    Простое число завершённых этапов не отражает реальную готовность."""
    if not stages:
        return 0
    weights = [_duration(s) if (s.start_date and s.end_date) else 1 for s in stages]
    return round(sum(s.percent * w for s, w in zip(stages, weights)) / sum(weights))


def forecast_ends(stages: list[WorkStage], today: date | None = None) -> dict[int, date | None]:
    """Прогноз окончания каждого этапа: начатый этап не может закончиться раньше, чем останется работы
    от сегодняшнего дня, а зависимый этап не начнётся, пока не закончится тот, от которого он зависит."""
    today = today or _today()
    result: dict[int, date | None] = {}
    for stage in stages:
        if stage.end_date is None:
            result[stage.id] = None
            continue
        start = stage.start_date or stage.end_date
        end = stage.end_date
        if stage.percent < 100 and start <= today:
            remaining = max(math.ceil(_duration(stage) * (100 - stage.percent) / 100), 1)
            end = max(end, today + timedelta(days=remaining - 1))
        dep_end = result.get(stage.depends_on_id) if stage.depends_on_id else None
        if stage.percent < 100 and dep_end and start <= dep_end:
            end = max(end, stage.end_date + timedelta(days=(dep_end + timedelta(days=1) - start).days))
        result[stage.id] = end
    return result


def _context(db: Session, project_id: int) -> dict:
    stages = list(db.scalars(select(WorkStage).where(WorkStage.project_id == project_id).order_by(WorkStage.position, WorkStage.id)))
    org_id = stages[0].organization_id if stages else None
    names = {u.id: u.name for u in db.scalars(select(User).where(User.organization_id == org_id))} if org_id else {}
    inspections: dict[int, str] = {}
    for item in db.scalars(select(Inspection).where(Inspection.project_id == project_id).order_by(Inspection.id)):
        inspections[item.stage_id] = item.status  # последняя по порядку: актуальное состояние
    return {"stages": stages, "by_id": {s.id: s for s in stages}, "forecast": forecast_ends(stages), "names": names, "inspections": inspections}


def _out(stage: WorkStage, ctx: dict, internal: bool = True) -> dict:
    today = _today()
    overdue = bool(stage.end_date and stage.end_date < today and stage.percent < 100)
    dep = ctx["by_id"].get(stage.depends_on_id) if stage.depends_on_id else None
    forecast = ctx["forecast"].get(stage.id)
    blocked_by = dep.name if dep is not None and dep.percent < 100 and stage.percent < 100 else None
    out = {
        "id": stage.id,
        "project_id": stage.project_id,
        "name": stage.name,
        "start_date": stage.start_date.isoformat() if stage.start_date else None,
        "end_date": stage.end_date.isoformat() if stage.end_date else None,
        "percent": stage.percent,
        "status": _status(stage),
        "overdue": overdue,
        "note": stage.note,
        "delay_reason": stage.delay_reason,
        "delay_days": (today - stage.end_date).days if overdue else 0,
        "forecast_end": forecast.isoformat() if forecast else None,
        "blocked_by": blocked_by,
        "accepted": stage.accepted_at is not None,
        "accepted_at": stage.accepted_at.isoformat() if stage.accepted_at else None,
        "inspection": ctx["inspections"].get(stage.id),
    }
    if internal:
        out.update({
            "depends_on_id": stage.depends_on_id,
            "responsible_id": stage.responsible_id,
            "responsible_name": ctx["names"].get(stage.responsible_id, "") if stage.responsible_id else "",
            # начало этапа раньше, чем (по прогнозу) освободится тот, от которого он зависит
            "conflict": bool(
                dep is not None and dep.percent < 100 and stage.start_date
                and (ctx["forecast"].get(dep.id) or dep.end_date or date.min) >= stage.start_date
            ),
            "needs_reason": bool(overdue and not stage.delay_reason),
        })
    return out


def _summary(ctx: dict) -> dict:
    ends = [s.end_date for s in ctx["stages"] if s.end_date]
    forecasts = [d for d in ctx["forecast"].values() if d]
    planned = max(ends) if ends else None
    forecast = max(forecasts) if forecasts else None
    return {
        "planned_end": planned.isoformat() if planned else None,
        "forecast_end": forecast.isoformat() if forecast else None,
        "deviation_days": (forecast - planned).days if planned and forecast else None,
    }


def _check_dates(start: date | None, end: date | None) -> None:
    if start and end and end < start:
        raise HTTPException(status_code=422, detail="dates_order")


def _own_stage(db: Session, user: User, stage_id: int) -> WorkStage:
    stage = db.get(WorkStage, stage_id)
    if stage is None or stage.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    return stage


def _check_dependency(db: Session, project_id: int, stage_id: int | None, depends_on_id: int | None) -> None:
    """Зависимость: этап из того же объекта, не сам на себя и без кругов."""
    if depends_on_id is None:
        return
    dep = db.get(WorkStage, depends_on_id)
    if dep is None or dep.project_id != project_id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    seen = set()
    cursor = dep
    while cursor is not None and cursor.id not in seen:
        if stage_id is not None and cursor.id == stage_id:
            raise HTTPException(status_code=422, detail="depends_cycle")
        seen.add(cursor.id)
        cursor = db.get(WorkStage, cursor.depends_on_id) if cursor.depends_on_id else None


def _schedule(db: Session, project: Project) -> dict:
    ctx = _context(db, project.id)
    return {
        "stages": [_out(s, ctx) for s in ctx["stages"]],
        "overall": overall_percent(ctx["stages"]),
        "customer_token": project.customer_token,
        **_summary(ctx),
    }


@router.get("/projects/{project_id}/stages")
def list_stages(project_id: int, user: User = Depends(require("stages.read")), db: Session = Depends(get_db)):
    return _schedule(db, own_project(db, user, project_id))


@router.post("/projects/{project_id}/stages", status_code=201)
def create_stage(project_id: int, payload: StageIn, user: User = Depends(require("stages.write")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    _check_dates(payload.start_date, payload.end_date)
    _check_dependency(db, project.id, None, payload.depends_on_id)
    check_user(db, user, payload.responsible_id)
    position = max((s.position for s in db.scalars(select(WorkStage).where(WorkStage.project_id == project.id))), default=-1) + 1
    stage = WorkStage(
        organization_id=project.organization_id, project_id=project.id, name=payload.name.strip(), position=position,
        start_date=payload.start_date, end_date=payload.end_date, percent=payload.percent, note=payload.note.strip(),
        depends_on_id=payload.depends_on_id, responsible_id=payload.responsible_id, delay_reason=payload.delay_reason.strip(),
    )
    db.add(stage)
    log_event(db, project.organization_id, project.id, "stage", f"Добавлен этап «{stage.name}»", user.name)
    db.commit()
    return _out(stage, _context(db, project.id))


@router.post("/projects/{project_id}/stages/template", status_code=201)
def house_template(project_id: int, user: User = Depends(require("stages.write")), db: Session = Depends(get_db)):
    """Типовой график дома, чтобы не вводить этапы руками. Только если этапов ещё нет. Этапы идут один за другим: каждый зависит от предыдущего."""
    project = own_project(db, user, project_id)
    if db.scalar(select(WorkStage.id).where(WorkStage.project_id == project.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="stages_exist")
    day = project.start_date or _today()
    previous = None
    for position, (name, length) in enumerate(HOUSE_TEMPLATE):
        end = day + timedelta(days=length - 1)
        stage = WorkStage(organization_id=project.organization_id, project_id=project.id, name=name, position=position, start_date=day, end_date=end)
        db.add(stage)
        db.flush()
        stage.depends_on_id = previous.id if previous is not None else None
        previous = stage
        day = end + timedelta(days=1)
    log_event(db, project.organization_id, project.id, "stage", "Составлен типовой график работ", user.name)
    db.commit()
    return _schedule(db, project)


@router.post("/projects/{project_id}/stages/{stage_id}/shift")
def shift_stages(project_id: int, stage_id: int, payload: ShiftIn, user: User = Depends(require("stages.write")), db: Session = Depends(get_db)):
    """Сдвигает этот этап и все следующие за ним на несколько дней: так двигают весь график, если стройка задержалась."""
    project = own_project(db, user, project_id)
    target = _own_stage(db, user, stage_id)
    if target.project_id != project.id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    delta = timedelta(days=payload.days)
    moving = False
    for stage in db.scalars(select(WorkStage).where(WorkStage.project_id == project.id).order_by(WorkStage.position, WorkStage.id)):
        if stage.id == target.id:
            moving = True
        if moving:
            if stage.start_date:
                stage.start_date += delta
            if stage.end_date:
                stage.end_date += delta
    sign = "+" if payload.days > 0 else ""
    log_event(db, project.organization_id, project.id, "stage", f"График сдвинут на {sign}{payload.days} дн., начиная с этапа «{target.name}»", user.name)
    db.commit()
    return _schedule(db, project)


@router.patch("/work-stages/{stage_id}")
def update_stage(stage_id: int, payload: StagePatch, user: User = Depends(require("stages.write")), db: Session = Depends(get_db)):
    stage = _own_stage(db, user, stage_id)
    changes = payload.model_dump(exclude_unset=True)
    old_percent = stage.percent
    start = changes.get("start_date", stage.start_date)
    end = changes.get("end_date", stage.end_date)
    _check_dates(start, end)
    if "depends_on_id" in changes:
        _check_dependency(db, stage.project_id, stage.id, changes["depends_on_id"])
    if "responsible_id" in changes:
        check_user(db, user, changes["responsible_id"])
    nullable = ("start_date", "end_date", "depends_on_id", "responsible_id")
    for key, value in changes.items():
        if key in ("name", "note", "delay_reason") and value is not None:
            value = value.strip()
        if value is None and key not in nullable:
            continue
        setattr(stage, key, value)
    if stage.percent < 100 and stage.accepted_at is not None:
        stage.accepted_at = None  # снова пошла работа: прежняя приёмка не действует
    if stage.percent != old_percent:
        done = " Этап завершён." if stage.percent >= 100 else ""
        log_event(db, stage.organization_id, stage.project_id, "stage", f"Этап «{stage.name}»: готовность {old_percent}% → {stage.percent}%.{done}", user.name)
    if changes.get("delay_reason"):
        log_event(db, stage.organization_id, stage.project_id, "stage", f"Причина задержки этапа «{stage.name}»: {stage.delay_reason}", user.name)
    db.commit()
    return _out(stage, _context(db, stage.project_id))


@router.delete("/work-stages/{stage_id}", status_code=204)
def delete_stage(stage_id: int, user: User = Depends(require("stages.write")), db: Session = Depends(get_db)):
    stage = _own_stage(db, user, stage_id)
    if db.scalar(select(Inspection.id).where(Inspection.stage_id == stage.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="stage_has_inspections")  # история приёмки не теряется
    for report in db.scalars(select(SiteReport).where(SiteReport.stage_id == stage.id)):
        report.stage_id = None  # фото остаются в объекте, просто без этапа
    for task in db.scalars(select(SiteTask).where(SiteTask.stage_id == stage.id)):
        task.stage_id = None
    for other in db.scalars(select(WorkStage).where(WorkStage.depends_on_id == stage.id)):
        other.depends_on_id = None
    db.delete(stage)
    db.commit()


# --- ссылка для заказчика ---

@router.post("/projects/{project_id}/customer-link")
def share_customer_link(project_id: int, user: User = Depends(require("projects.write")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    if not project.customer_token:
        project.customer_token = secrets.token_urlsafe(18)
        db.commit()
    path = f"/customer.html?t={project.customer_token}"
    return {"token": project.customer_token, "path": path, "url": f"{config.BASE_URL}{path}" if config.BASE_URL else ""}


@router.delete("/projects/{project_id}/customer-link", status_code=204)
def unshare_customer_link(project_id: int, user: User = Depends(require("projects.write")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    if project.customer_token:
        project.customer_token = None
        db.commit()


@router.get("/public/customer/{token}")
def public_customer(token: str, request: Request, db: Session = Depends(get_db)):
    """Что видит заказчик: объект, этапы, сроки и готовность. Денег, договоров и внутренних документов здесь нет."""
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:ip", ip, 240, timedelta(hours=1))
    ratelimit.hit(db, "customer:ip", ip)
    db.commit()
    if not token or len(token) > 60:
        raise HTTPException(status_code=404, detail="link_not_found")
    project = db.scalar(select(Project).where(Project.customer_token == token))
    if project is None:
        raise HTTPException(status_code=404, detail="link_not_found")
    org = db.get(Organization, project.organization_id)
    ctx = _context(db, project.id)
    return {
        "company": {"name": org.name, "phone": org.phone, "email": org.email},
        "project": {"name": project.name, "address": project.address},
        "stages": [_out(s, ctx, internal=False) for s in ctx["stages"]],
        "overall": overall_percent(ctx["stages"]),
        "schedule": _summary(ctx),
        "tasks": [task_out(t) for t in project_tasks(db, project.id)],
        "activity": [event_out(e) for e in recent_events(db, project.id, 30)],
        "camera": public_camera(project),
        "reports": [report_out(r, f"/public/customer/{token}/reports") for r in project_reports(db, project.id)],
        "docs": [doc_out(db, d, f"/public/customer/{token}/docs") for d in db.scalars(select(ProjectDoc).where(ProjectDoc.project_id == project.id).order_by(ProjectDoc.created_at.desc(), ProjectDoc.id.desc()))],
    }
