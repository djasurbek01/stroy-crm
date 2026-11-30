"""Проверки, что связанные записи принадлежат организации пользователя."""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from .biz_models import Contract
from .models import Counterparty, Project, User


def own_project(db: Session, user: User, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="project_not_found")
    return project


def check_counterparty(db: Session, user: User, counterparty_id: int | None) -> None:
    if counterparty_id is None:
        return
    item = db.get(Counterparty, counterparty_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="counterparty_not_found")


def check_user(db: Session, user: User, user_id: int | None) -> None:
    if user_id is None:
        return
    other = db.get(User, user_id)
    if other is None or other.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="assignee_not_found")


def check_contract(db: Session, user: User, contract_id: int | None) -> None:
    if contract_id is None:
        return
    item = db.get(Contract, contract_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="contract_not_found")
