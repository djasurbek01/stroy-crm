from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config
from ..access import check_user
from ..permissions import require
from ..deps import current_user, get_db
from ..models import Organization, Project, User
from ..schemas import ProjectIn, ProjectOut, ProjectPatch

router = APIRouter(prefix="/projects", tags=["projects"])


def _get_own(db: Session, user: User, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="project_not_found")
    return project


@router.get("", response_model=list[ProjectOut])
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = (
        select(Project)
        .where(Project.organization_id == user.organization_id)
        .order_by(Project.id)
    )
    return db.scalars(query).all()


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(
    payload: ProjectIn,
    user: User = Depends(require("projects.write")),
    db: Session = Depends(get_db),
):
    org = db.get(Organization, user.organization_id)
    limit = config.PLAN_LIMITS[org.plan]["projects"]
    count = db.scalar(
        select(func.count())
        .select_from(Project)
        .where(Project.organization_id == org.id, Project.is_demo.is_(False))
    )
    if count >= limit:
        raise HTTPException(status_code=403, detail="project_limit_reached")
    check_user(db, user, payload.manager_id)
    check_user(db, user, payload.foreman_id)
    project = Project(organization_id=org.id, **payload.model_dump())
    db.add(project)
    db.commit()
    return project


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return _get_own(db, user, project_id)


@router.patch("/{project_id}", response_model=ProjectOut)
def patch_project(
    project_id: int,
    payload: ProjectPatch,
    user: User = Depends(require("projects.write")),
    db: Session = Depends(get_db),
):
    project = _get_own(db, user, project_id)
    changes = payload.model_dump(exclude_unset=True)
    for field in ("manager_id", "foreman_id"):
        if field in changes:
            check_user(db, user, changes[field])
    for field, value in changes.items():
        if field == "contract_value" and value is None:
            continue  # договорная стоимость не бывает пустой
        setattr(project, field, value)
    db.commit()
    return project
