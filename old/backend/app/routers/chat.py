"""Чат объекта: сотрудники подрядчика и заказчик (по ссылке) в одной переписке."""
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ratelimit, telegram
from ..access import own_project
from ..deps import get_db
from ..models import Project, User
from ..permissions import require
from ..site_models import ChatMessage, ChatSeen

router = APIRouter(tags=["chat"])

Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
PAGE = 200


class MessageIn(BaseModel):
    body: Body


class CustomerMessageIn(MessageIn):
    name: str = Field(default="", max_length=120)


class SeenIn(BaseModel):
    last_id: int = Field(ge=0)


def message_out(m: ChatMessage) -> dict:
    return {"id": m.id, "side": m.side, "author": m.author, "body": m.body, "created_at": m.created_at.isoformat() if m.created_at else None}


def _messages(db: Session, project_id: int, after: int) -> list[ChatMessage]:
    """Последние сообщения: при первой загрузке хвост переписки, при опросе только новые."""
    query = select(ChatMessage).where(ChatMessage.project_id == project_id, ChatMessage.id > after).order_by(ChatMessage.id.desc()).limit(PAGE)
    return list(reversed(list(db.scalars(query))))


def _staff_ids(db: Session, organization_id: int) -> set[int]:
    return set(db.scalars(select(User.id).where(User.organization_id == organization_id, User.role.in_(("owner", "foreman", "pm")))).all())


@router.get("/projects/{project_id}/chat")
def staff_chat(project_id: int, after: int = 0, user: User = Depends(require("chat.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    seen = db.scalar(select(ChatSeen.last_id).where(ChatSeen.user_id == user.id, ChatSeen.project_id == project_id)) or 0
    unread = len(db.scalars(select(ChatMessage.id).where(ChatMessage.project_id == project_id, ChatMessage.id > seen, ChatMessage.side == "customer")).all())
    return {"messages": [message_out(m) for m in _messages(db, project_id, after)], "last_seen_id": seen, "unread": unread}


@router.post("/projects/{project_id}/chat", status_code=201)
def staff_send(project_id: int, payload: MessageIn, user: User = Depends(require("chat.write")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    message = ChatMessage(organization_id=project.organization_id, project_id=project.id, side="staff", user_id=user.id, author=user.name, body=payload.body)
    db.add(message)
    db.commit()
    return message_out(message)


@router.post("/projects/{project_id}/chat/seen", status_code=204)
def staff_seen(project_id: int, payload: SeenIn, user: User = Depends(require("chat.read")), db: Session = Depends(get_db)):
    project = own_project(db, user, project_id)
    row = db.scalar(select(ChatSeen).where(ChatSeen.user_id == user.id, ChatSeen.project_id == project.id))
    if row is None:
        db.add(ChatSeen(organization_id=project.organization_id, project_id=project.id, user_id=user.id, last_id=payload.last_id))
    elif payload.last_id > row.last_id:
        row.last_id = payload.last_id
    db.commit()


def _project_by_token(db: Session, token: str) -> Project:
    project = db.scalar(select(Project).where(Project.customer_token == token)) if token and len(token) <= 60 else None
    if project is None:
        raise HTTPException(status_code=404, detail="link_not_found")
    return project


@router.get("/public/customer/{token}/chat")
def customer_chat(token: str, request: Request, after: int = 0, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:chatpoll", ip, 1500, timedelta(hours=1))
    ratelimit.hit(db, "customer:chatpoll", ip)
    db.commit()
    project = _project_by_token(db, token)
    return {"messages": [message_out(m) for m in _messages(db, project.id, after)]}


@router.post("/public/customer/{token}/chat", status_code=201)
def customer_send(token: str, payload: CustomerMessageIn, request: Request, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:chatsend", ip, 60, timedelta(hours=1))
    ratelimit.hit(db, "customer:chatsend", ip)
    db.commit()
    project = _project_by_token(db, token)
    who = payload.name.strip() or "Заказчик"
    message = ChatMessage(organization_id=project.organization_id, project_id=project.id, side="customer", author=who, body=payload.body)
    db.add(message)
    db.commit()
    preview = payload.body if len(payload.body) <= 120 else payload.body[:117] + "..."
    telegram.notify_users(db, _staff_ids(db, project.organization_id), f"{who} (заказчик) пишет в чате объекта «{project.name}»: {preview}")
    return message_out(message)
