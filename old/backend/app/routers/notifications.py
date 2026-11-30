"""Центр уведомлений: что произошло и требует внимания сотрудника."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..deps import current_user, get_db
from ..models import User
from ..ops_models import Notification

router = APIRouter(tags=["notifications"])


class ReadIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=200)
    all: bool = False


def _out(n: Notification) -> dict:
    return {
        "id": n.id,
        "project_id": n.project_id,
        "text": n.text,
        "link": n.link,
        "created_at": n.created_at.isoformat() if n.created_at else None,
        "read": n.read_at is not None,
    }


@router.get("/notifications")
def list_notifications(unread: bool = False, limit: int = 50, user: User = Depends(current_user), db: Session = Depends(get_db)):
    limit = max(1, min(limit, 200))
    query = select(Notification).where(Notification.user_id == user.id)
    if unread:
        query = query.where(Notification.read_at.is_(None))
    rows = db.scalars(query.order_by(Notification.id.desc()).limit(limit)).all()
    count = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)))
    return {"items": [_out(n) for n in rows], "unread": count}


@router.post("/notifications/read", status_code=204)
def mark_read(payload: ReadIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Отметить прочитанными: список `ids` или все сразу (`all`)."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    query = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if not payload.all:
        query = query.where(Notification.id.in_(payload.ids or [0]))
    db.execute(query.values(read_at=now))
    db.commit()
