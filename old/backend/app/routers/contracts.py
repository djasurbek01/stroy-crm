from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import check_counterparty, own_project
from ..biz_models import Contract
from ..biz_schemas import ContractIn, ContractOut, ContractPatch
from ..permissions import require
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..models import User

router = APIRouter(tags=["contracts"])


def _own_contract(db: Session, user: User, contract_id: int) -> Contract:
    item = db.get(Contract, contract_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="contract_not_found")
    return item


@router.post("/projects/{project_id}/contracts", response_model=ContractOut, status_code=201)
def create_contract(
    project_id: int,
    payload: ContractIn,
    user: User = Depends(require("contracts.write")),
    db: Session = Depends(get_db),
):
    own_project(db, user, project_id)
    check_counterparty(db, user, payload.counterparty_id)
    item = Contract(
        organization_id=user.organization_id, project_id=project_id, **payload.model_dump()
    )
    db.add(item)
    db.commit()
    return item


@router.get("/contracts", response_model=list[ContractOut])
def list_contracts(
    project_id: int | None = None,
    status: str | None = None,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Contract).where(Contract.organization_id == user.organization_id)
    if project_id is not None:
        query = query.where(Contract.project_id == project_id)
    if status:
        query = query.where(Contract.status == status)
    return db.scalars(paging.apply(db, query.order_by(Contract.id))).all()


@router.get("/contracts/{contract_id}", response_model=ContractOut)
def get_contract(
    contract_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return _own_contract(db, user, contract_id)


@router.patch("/contracts/{contract_id}", response_model=ContractOut)
def patch_contract(
    contract_id: int,
    payload: ContractPatch,
    user: User = Depends(require("contracts.write")),
    db: Session = Depends(get_db),
):
    item = _own_contract(db, user, contract_id)
    changes = payload.model_dump(exclude_unset=True)
    check_counterparty(db, user, changes.get("counterparty_id"))
    for field, value in changes.items():
        setattr(item, field, value)
    db.commit()
    return item
