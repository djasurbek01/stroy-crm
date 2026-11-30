"""Контроль качества: приёмка этапов. Прораб отправляет завершённый этап на проверку, ответственный принимает его
или фиксирует замечания. На каждое замечание создаётся задача на исправление, после исправления этап проверяют снова."""
from datetime import date, datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import notify
from ..access import own_project
from ..activity import log_event
from ..deps import get_db
from ..models import Project, User
from ..ops_models import Inspection, InspectionRemark
from ..permissions import require
from ..site_models import SiteReport, SiteTask, WorkStage

router = APIRouter(tags=["inspections"])

RemarkText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class RemarkIn(BaseModel):
    text: RemarkText
    report_id: int | None = None  # фото замечания из фото- и видеоотчётов объекта


class RequestIn(BaseModel):
    stage_id: int
    scheduled_date: date | None = None
    notes: str = Field(default="", max_length=1000)


class ResultIn(BaseModel):
    result: Literal["passed", "failed"]
    notes: str = Field(default="", max_length=1000)
    fix_by: date | None = None
    remarks: list[RemarkIn] = Field(default_factory=list, max_length=30)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _out(db: Session, item: Inspection, stage_names: dict[int, str]) -> dict:
    remarks = list(db.scalars(select(InspectionRemark).where(InspectionRemark.inspection_id == item.id).order_by(InspectionRemark.id)))
    tasks = {t.id: t for t in db.scalars(select(SiteTask).where(SiteTask.id.in_([r.task_id for r in remarks if r.task_id])))} if remarks else {}
    rows = []
    for r in remarks:
        task = tasks.get(r.task_id) if r.task_id else None
        rows.append({
            "id": r.id, "text": r.text, "report_id": r.report_id, "task_id": r.task_id,
            "task_status": task.status if task else None,
            "fixed": bool(task and task.status == "done") or (r.task_id is None and bool(remarks)),
        })
    return {
        "id": item.id,
        "project_id": item.project_id,
        "stage_id": item.stage_id,
        "stage_name": stage_names.get(item.stage_id, ""),
        "status": item.status,
        "requested_by": item.requested_by,
        "inspector": item.inspector,
        "scheduled_date": item.scheduled_date.isoformat() if item.scheduled_date else None,
        "inspected_at": item.inspected_at.isoformat() if item.inspected_at else None,
        "notes": item.notes,
        "fix_by": item.fix_by.isoformat() if item.fix_by else None,
        "previous_id": item.previous_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "remarks": rows,
        "all_fixed": bool(rows) and all(r["fixed"] for r in rows),
    }


def _stage_names(db: Session, project_id: int) -> dict[int, str]:
    return {s.id: s.name for s in db.scalars(select(WorkStage).where(WorkStage.project_id == project_id))}


def _own_inspection(db: Session, user: User, inspection_id: int) -> Inspection:
    item = db.get(Inspection, inspection_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="inspection_not_found")
    return item


def _link(project_id: int) -> str:
    return f"#/project/{project_id}/quality"


@router.get("/projects/{project_id}/inspections")
def list_inspections(project_id: int, stage_id: int | None = None, user: User = Depends(require("inspections.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    query = select(Inspection).where(Inspection.project_id == project_id)
    if stage_id is not None:
        query = query.where(Inspection.stage_id == stage_id)
    names = _stage_names(db, project_id)
    return [_out(db, i, names) for i in db.scalars(query.order_by(Inspection.id.desc()))]


def _create_request(db: Session, user: User, project: Project, stage: WorkStage, scheduled: date | None, notes: str, previous: Inspection | None) -> Inspection:
    if stage.percent < 100:
        raise HTTPException(status_code=409, detail="stage_not_complete")
    item = Inspection(
        organization_id=project.organization_id, project_id=project.id, stage_id=stage.id, status="requested", requested_by=user.name,
        scheduled_date=scheduled, notes=notes.strip(), previous_id=previous.id if previous else None,
    )
    db.add(item)
    db.flush()
    log_event(db, project.organization_id, project.id, "stage", f"Этап «{stage.name}» отправлен на приёмку", user.name)
    notify.push(db, project.organization_id, notify.people(db, project.organization_id, ("owner", "pm")),
                f"Этап «{stage.name}» ждёт приёмки («{project.name}»)", project_id=project.id, link=_link(project.id), except_user=user.id)
    return item


@router.post("/projects/{project_id}/inspections", status_code=201)
def request_inspection(project_id: int, payload: RequestIn, user: User = Depends(require("inspections.request")), db: Session = Depends(get_db)):
    """Отправить завершённый этап на приёмку."""
    project = own_project(db, user, project_id)
    stage = db.get(WorkStage, payload.stage_id)
    if stage is None or stage.project_id != project.id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    last = db.scalar(select(Inspection).where(Inspection.stage_id == stage.id).order_by(Inspection.id.desc()))
    if last is not None:
        if last.status == "requested":
            raise HTTPException(status_code=409, detail="inspection_open")
        if last.status == "failed":
            raise HTTPException(status_code=409, detail="use_reinspect")
        if last.status == "passed" and stage.accepted_at is not None:
            raise HTTPException(status_code=409, detail="already_accepted")
    item = _create_request(db, user, project, stage, payload.scheduled_date, payload.notes, None)
    db.commit()
    return _out(db, item, _stage_names(db, project.id))


@router.post("/inspections/{inspection_id}/result")
def inspection_result(inspection_id: int, payload: ResultIn, user: User = Depends(require("inspections.perform")), db: Session = Depends(get_db)):
    """Принять этап или зафиксировать замечания (на каждое создаётся задача на исправление)."""
    item = _own_inspection(db, user, inspection_id)
    if item.status != "requested":
        raise HTTPException(status_code=409, detail="inspection_closed")
    project = db.get(Project, item.project_id)
    stage = db.get(WorkStage, item.stage_id)
    if payload.result == "failed":
        if not payload.remarks:
            raise HTTPException(status_code=422, detail="remarks_required")
        if payload.fix_by is None:
            raise HTTPException(status_code=422, detail="fix_by_required")
    for remark in payload.remarks:
        if remark.report_id is not None:
            report = db.get(SiteReport, remark.report_id)
            if report is None or report.project_id != item.project_id:
                raise HTTPException(status_code=404, detail="report_not_found")
    item.status = payload.result
    item.inspector = user.name
    item.inspected_at = _now()
    item.notes = payload.notes.strip() or item.notes
    item.fix_by = payload.fix_by
    if payload.result == "passed":
        stage.accepted_at = _now()
        log_event(db, item.organization_id, item.project_id, "stage", f"Этап «{stage.name}» принят", user.name)
        notify.push(db, item.organization_id, notify.people(db, item.organization_id, ("owner", "pm", "foreman")),
                    f"Этап «{stage.name}» принят («{project.name}»)", project_id=project.id, link=_link(project.id), except_user=user.id)
    else:
        stage.accepted_at = None
        for remark in payload.remarks:
            task = SiteTask(
                organization_id=item.organization_id, project_id=item.project_id, kind="order", side="contractor", source="staff",
                title=f"Исправить замечание: {remark.text[:250]}", note=f"Приёмка этапа «{stage.name}»", author=user.name,
                due_date=payload.fix_by, priority="high", assignee_id=stage.responsible_id, stage_id=stage.id,
            )
            db.add(task)
            db.flush()
            db.add(InspectionRemark(organization_id=item.organization_id, inspection_id=item.id, text=remark.text, report_id=remark.report_id, task_id=task.id))
        log_event(db, item.organization_id, item.project_id, "stage", f"Приёмка этапа «{stage.name}»: замечаний {len(payload.remarks)}", user.name)
        notify.push(db, item.organization_id, notify.people(db, item.organization_id, ("owner", "pm", "foreman")) | {stage.responsible_id},
                    f"Приёмка этапа «{stage.name}»: замечаний {len(payload.remarks)}, исправить до {payload.fix_by.strftime('%d.%m.%Y')} («{project.name}»)",
                    project_id=project.id, link=_link(project.id), except_user=user.id)
    db.commit()
    return _out(db, item, _stage_names(db, item.project_id))


@router.post("/inspections/{inspection_id}/reinspect", status_code=201)
def reinspect(inspection_id: int, user: User = Depends(require("inspections.request")), db: Session = Depends(get_db)):
    """Повторная проверка: после того как все замечания исправлены."""
    previous = _own_inspection(db, user, inspection_id)
    if previous.status != "failed":
        raise HTTPException(status_code=409, detail="not_failed")
    if db.scalar(select(Inspection.id).where(Inspection.previous_id == previous.id)) is not None:
        raise HTTPException(status_code=409, detail="inspection_open")
    names = _stage_names(db, previous.project_id)
    if not _out(db, previous, names)["all_fixed"]:
        raise HTTPException(status_code=409, detail="remarks_open")
    project = db.get(Project, previous.project_id)
    stage = db.get(WorkStage, previous.stage_id)
    item = _create_request(db, user, project, stage, None, "", previous)
    db.commit()
    return _out(db, item, names)
