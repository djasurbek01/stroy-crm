"""Проектная документация: файл, версии, цепочка виз по порядку, «передано в работу».
Виза заказчика ставится по его ссылке. Предыдущие версии файла не хранятся (экономим диск), а решения по визам остаются."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ratelimit, storage, telegram
from ..activity import log_event
from ..access import check_user, own_project
from ..deps import current_user, get_db
from ..models import Project, User
from ..permissions import require
from ..site_models import DocVisa, ProjectDoc

router = APIRouter(tags=["project-docs"])

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MAX_STEPS = 10


class StepIn(BaseModel):
    label: Label
    side: Literal["staff", "customer"] = "staff"
    user_id: int | None = None


class DecideIn(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: str = Field(default="", max_length=1000)


class CustomerDecideIn(DecideIn):
    name: str = Field(default="", max_length=120)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _visas(db: Session, doc: ProjectDoc, all_versions: bool = False) -> list[DocVisa]:
    query = select(DocVisa).where(DocVisa.doc_id == doc.id)
    if not all_versions:
        query = query.where(DocVisa.version == doc.version)
    return list(db.scalars(query.order_by(DocVisa.version, DocVisa.position, DocVisa.id)))


def _active(visas: list[DocVisa]) -> DocVisa | None:
    """Следующая к подписанию виза. Если кто-то отказал, цепочка стоит."""
    for v in visas:
        if v.decision == "rejected":
            return None
        if v.decision == "pending":
            return v
    return None


def _recompute(doc: ProjectDoc, visas: list[DocVisa]) -> None:
    if any(v.decision == "rejected" for v in visas):
        doc.status = "rejected"
    elif visas and all(v.decision == "approved" for v in visas):
        doc.status = "in_work" if doc.released_at else "approved"
    else:
        doc.status = "on_review"


def doc_out(db: Session, doc: ProjectDoc, public_prefix: str | None = None) -> dict:
    visas = _visas(db, doc)
    active = _active(visas)
    internal = public_prefix is None
    return {
        "id": doc.id,
        "project_id": doc.project_id,
        "title": doc.title,
        "section": doc.section,
        "filename": doc.filename,
        "version": doc.version,
        "status": doc.status,
        "created_by": doc.created_by,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "released_at": doc.released_at.isoformat() if doc.released_at else None,
        "released_by": doc.released_by,
        "url": f"/proj-docs/{doc.id}/file" if internal else f"{public_prefix}/{doc.id}/file",
        "active_visa_id": active.id if active else None,
        "visas": [
            {
                "id": v.id, "label": v.label, "side": v.side, "decision": v.decision, "comment": v.comment,
                "decided_by": v.decided_by, "decided_at": v.decided_at.isoformat() if v.decided_at else None,
                **({"user_id": v.user_id} if internal else {}),
            }
            for v in visas
        ],
    }


def _own_doc(db: Session, user: User, doc_id: int) -> ProjectDoc:
    doc = db.get(ProjectDoc, doc_id)
    if doc is None or doc.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="pdoc_not_found")
    return doc


def _parse_chain(db: Session, user: User, raw: str) -> list[StepIn]:
    try:
        data = json.loads(raw or "[]")
        steps = [StepIn(**item) for item in data]
    except (ValueError, TypeError, ValidationError):
        raise HTTPException(status_code=422, detail="chain_invalid")
    if not steps:
        raise HTTPException(status_code=422, detail="chain_required")
    if len(steps) > MAX_STEPS:
        raise HTTPException(status_code=422, detail="chain_too_long")
    for step in steps:
        check_user(db, user, step.user_id if step.side == "staff" else None)
    return steps


def _staff_ids(db: Session, organization_id: int) -> set[int]:
    return set(db.scalars(select(User.id).where(User.organization_id == organization_id, User.role.in_(("owner", "foreman", "pm")))).all())


@router.get("/projects/{project_id}/proj-docs")
def list_project_docs(project_id: int, user: User = Depends(require("pdocs.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    docs = db.scalars(select(ProjectDoc).where(ProjectDoc.project_id == project_id).order_by(ProjectDoc.created_at.desc(), ProjectDoc.id.desc())).all()
    return [doc_out(db, d) for d in docs]


@router.post("/projects/{project_id}/proj-docs", status_code=201)
def create_project_doc(
    project_id: int,
    title: str = Form(min_length=1, max_length=300),
    chain: str = Form(default="[]"),
    section: str = Form(default="", max_length=60),
    file: UploadFile = File(...),
    user: User = Depends(require("pdocs.write")),
    db: Session = Depends(get_db),
):
    project = own_project(db, user, project_id)
    if not title.strip():
        raise HTTPException(status_code=422, detail="title_required")
    steps = _parse_chain(db, user, chain)
    filename, path, size = storage.save_upload(project.organization_id, file)
    doc = ProjectDoc(
        organization_id=project.organization_id, project_id=project.id, title=title.strip(), section=section.strip(),
        filename=filename, path=path, size=size, version=1, status="on_review", created_by=user.name,
    )
    db.add(doc)
    db.flush()
    for position, step in enumerate(steps):
        db.add(DocVisa(organization_id=project.organization_id, doc_id=doc.id, version=1, position=position, label=step.label,
                       side=step.side, user_id=step.user_id if step.side == "staff" else None))
    log_event(db, project.organization_id, project.id, "doc", f"Документ на визировании: {doc.title}", user.name)
    db.commit()
    return doc_out(db, doc)


@router.post("/proj-docs/{doc_id}/version", status_code=201)
def new_version(doc_id: int, file: UploadFile = File(...), user: User = Depends(require("pdocs.write")), db: Session = Depends(get_db)):
    """Новая версия файла: визы запускаются заново с теми же людьми."""
    doc = _own_doc(db, user, doc_id)
    previous = _visas(db, doc)
    filename, path, size = storage.save_upload(doc.organization_id, file)
    old_path = doc.path
    doc.version += 1
    doc.filename, doc.path, doc.size = filename, path, size
    doc.status, doc.released_at, doc.released_by = "on_review", None, ""
    for v in previous:
        db.add(DocVisa(organization_id=doc.organization_id, doc_id=doc.id, version=doc.version, position=v.position, label=v.label, side=v.side, user_id=v.user_id))
    log_event(db, doc.organization_id, doc.project_id, "doc", f"Новая версия {doc.version}: {doc.title}", user.name)
    db.commit()
    try:
        Path(storage.full_path(old_path)).unlink(missing_ok=True)
    except OSError:
        pass
    return doc_out(db, doc)


def _decide(db: Session, doc: ProjectDoc, visa: DocVisa, payload: DecideIn, who: str) -> None:
    visas = _visas(db, doc)
    active = _active(visas)
    if visa.version != doc.version or active is None or active.id != visa.id:
        raise HTTPException(status_code=409, detail="visa_not_active")
    visa.decision = payload.decision
    visa.comment = payload.comment.strip()
    visa.decided_by = who
    visa.decided_at = _now()
    _recompute(doc, visas)
    verb = "подписана" if payload.decision == "approved" else "отклонена"
    log_event(db, doc.organization_id, doc.project_id, "doc", f"Виза «{visa.label}» {verb}: {doc.title}", who)


@router.post("/proj-docs/{doc_id}/visas/{visa_id}/decide")
def staff_decide(doc_id: int, visa_id: int, payload: DecideIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = _own_doc(db, user, doc_id)
    visa = db.get(DocVisa, visa_id)
    if visa is None or visa.doc_id != doc.id:
        raise HTTPException(status_code=404, detail="visa_not_found")
    if visa.side != "staff" or not (user.role == "owner" or user.id == visa.user_id):
        raise HTTPException(status_code=403, detail="not_your_visa")
    _decide(db, doc, visa, payload, user.name)
    db.commit()
    return doc_out(db, doc)


@router.post("/proj-docs/{doc_id}/release")
def release(doc_id: int, user: User = Depends(require("pdocs.write")), db: Session = Depends(get_db)):
    """«Передать в работу»: можно только когда все визы подписаны."""
    doc = _own_doc(db, user, doc_id)
    if doc.status != "approved":
        raise HTTPException(status_code=409, detail="not_approved")
    doc.status, doc.released_at, doc.released_by = "in_work", _now(), user.name
    log_event(db, doc.organization_id, doc.project_id, "doc", f"Передано в работу: {doc.title}", user.name)
    db.commit()
    return doc_out(db, doc)


@router.delete("/proj-docs/{doc_id}", status_code=204)
def delete_project_doc(doc_id: int, user: User = Depends(require("pdocs.write")), db: Session = Depends(get_db)):
    doc = _own_doc(db, user, doc_id)
    path = storage.full_path(doc.path)
    for v in _visas(db, doc, all_versions=True):
        db.delete(v)
    db.delete(doc)
    db.commit()
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


@router.get("/proj-docs/{doc_id}/file")
def doc_file(doc_id: int, user: User = Depends(require("pdocs.read")), db: Session = Depends(get_db)):
    doc = _own_doc(db, user, doc_id)
    path = storage.full_path(doc.path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="pdoc_not_found")
    return FileResponse(path, filename=doc.filename)


# --- со стороны заказчика, по ссылке ---

def _public(db: Session, token: str, doc_id: int, request: Request, bucket: str, limit: int) -> tuple[Project, ProjectDoc]:
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, bucket, ip, limit, timedelta(hours=1))
    ratelimit.hit(db, bucket, ip)
    db.commit()
    project = db.scalar(select(Project).where(Project.customer_token == token)) if token and len(token) <= 60 else None
    doc = db.get(ProjectDoc, doc_id) if project else None
    if project is None or doc is None or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="pdoc_not_found")
    return project, doc


@router.get("/public/customer/{token}/docs/{doc_id}/file")
def customer_doc_file(token: str, doc_id: int, request: Request, db: Session = Depends(get_db)):
    _, doc = _public(db, token, doc_id, request, "customer:docfile", 300)
    path = storage.full_path(doc.path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="pdoc_not_found")
    return FileResponse(path, filename=doc.filename)


@router.post("/public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide")
def customer_decide(token: str, doc_id: int, visa_id: int, payload: CustomerDecideIn, request: Request, db: Session = Depends(get_db)):
    """Заказчик ставит свою визу, когда до неё дошла очередь."""
    project, doc = _public(db, token, doc_id, request, "customer:visa", 40)
    visa = db.get(DocVisa, visa_id)
    if visa is None or visa.doc_id != doc.id:
        raise HTTPException(status_code=404, detail="visa_not_found")
    if visa.side != "customer":
        raise HTTPException(status_code=403, detail="not_customer_visa")
    who = payload.name.strip() or "Заказчик"
    _decide(db, doc, visa, payload, who)
    db.commit()
    verb = "согласовал" if payload.decision == "approved" else "отклонил"
    telegram.notify_users(db, _staff_ids(db, project.organization_id), f"{who} (заказчик) {verb} документ «{doc.title}» по объекту «{project.name}»")
    return doc_out(db, doc, f"/public/customer/{token}/docs")
