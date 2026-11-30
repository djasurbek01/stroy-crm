from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, config
from ..biz_schemas import PasswordSet, TeamMemberIn, TeamMemberOut
from ..deps import current_user, get_db
from ..models import Organization, User
from ..permissions import require
from ..security import check_password_strength, hash_password

router = APIRouter(prefix="/team", tags=["team"])


@router.get("", response_model=list[TeamMemberOut])
def list_team(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = (
        select(User).where(User.organization_id == user.organization_id).order_by(User.id)
    )
    return db.scalars(query).all()


@router.post("", response_model=TeamMemberOut, status_code=201)
def add_member(
    payload: TeamMemberIn,
    user: User = Depends(require("team.manage")),
    db: Session = Depends(get_db),
):
    if check_password_strength(payload.password, payload.email):
        raise HTTPException(status_code=422, detail="weak_password")
    org = db.get(Organization, user.organization_id)
    limit = config.PLAN_LIMITS[org.plan]["users"]
    count = db.scalar(
        select(func.count()).select_from(User).where(User.organization_id == org.id)
    )
    if count >= limit:
        raise HTTPException(status_code=403, detail="user_limit_reached")
    email = payload.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="email_taken")
    member = User(
        organization_id=org.id,
        email=email,
        password_hash=hash_password(payload.password),
        name=payload.name,
        role=payload.role,
    )
    db.add(member)
    db.flush()
    audit.log(db, user, "create", "user", member.id, f"Добавлен сотрудник {member.name} ({member.role})")
    db.commit()
    return member


@router.post("/{user_id}/password", status_code=204)
def set_member_password(
    user_id: int,
    payload: PasswordSet,
    user: User = Depends(require("team.manage")),
    db: Session = Depends(get_db),
):
    """Владелец задаёт сотруднику новый пароль, например если тот забыл. Старые входы сотрудника закрываются."""
    member = db.get(User, user_id)
    if member is None or member.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="user_not_found")
    if member.id == user.id:
        raise HTTPException(status_code=409, detail="use_change_password")
    if check_password_strength(payload.password, member.email):
        raise HTTPException(status_code=422, detail="weak_password")
    member.password_hash = hash_password(payload.password)
    member.token_version += 1
    audit.log(db, user, "update", "user", member.id, f"Владелец сменил пароль сотрудника {member.name}")
    db.commit()
