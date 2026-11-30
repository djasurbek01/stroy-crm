"""Лента событий объекта и ссылка на камеру."""
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import own_project
from ..activity import event_out
from ..deps import get_db
from ..models import Project, User
from ..permissions import require
from ..site_models import ActivityEvent

router = APIRouter(tags=["site-extras"])

URL_RE = re.compile(r"^https://[^\s<>\"']{4,490}$")


class CameraIn(BaseModel):
    url: str | None = Field(default=None, max_length=500)
    label: str = Field(default="", max_length=120)
    public: bool = False


def recent_events(db: Session, project_id: int, limit: int = 50) -> list[ActivityEvent]:
    query = select(ActivityEvent).where(ActivityEvent.project_id == project_id).order_by(ActivityEvent.created_at.desc(), ActivityEvent.id.desc()).limit(limit)
    return list(db.scalars(query))


def camera_out(project: Project) -> dict:
    return {"url": project.camera_url, "label": project.camera_label, "public": bool(project.camera_public)}


def public_camera(project: Project) -> dict | None:
    """Заказчик видит камеру, только если подрядчик это разрешил."""
    if project.camera_url and project.camera_public:
        return {"url": project.camera_url, "label": project.camera_label or "Камера на объекте"}
    return None


@router.get("/projects/{project_id}/activity")
def project_activity(project_id: int, user: User = Depends(require("feed.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    return [event_out(e) for e in recent_events(db, project_id)]


@router.get("/projects/{project_id}/camera")
def get_camera(project_id: int, user: User = Depends(require("camera.read")), db: Session = Depends(get_db)):
    return camera_out(own_project(db, user, project_id))


@router.put("/projects/{project_id}/camera")
def set_camera(project_id: int, payload: CameraIn, user: User = Depends(require("camera.write")), db: Session = Depends(get_db)):
    """Сохраняет ссылку на трансляцию. Принимаем только https: другие схемы (javascript:, file:) отбрасываются."""
    project = own_project(db, user, project_id)
    url = (payload.url or "").strip() or None
    if url and not URL_RE.match(url):
        raise HTTPException(status_code=422, detail="camera_url_invalid")
    project.camera_url = url
    project.camera_label = payload.label.strip()
    project.camera_public = bool(payload.public and url)
    db.commit()
    return camera_out(project)
