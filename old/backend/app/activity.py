"""Лента событий объекта. Запись добавляется в ту же транзакцию, что и само действие: нет действия, нет и записи."""
from sqlalchemy.orm import Session

from .site_models import ActivityEvent


def log_event(db: Session, organization_id: int, project_id: int, kind: str, text: str, actor: str = "") -> None:
    db.add(ActivityEvent(organization_id=organization_id, project_id=project_id, kind=kind, text=text[:300], actor=actor[:120]))


def event_out(event: ActivityEvent) -> dict:
    return {
        "id": event.id,
        "kind": event.kind,
        "text": event.text,
        "actor": event.actor,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }
