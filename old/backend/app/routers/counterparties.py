from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..permissions import require
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..models import Counterparty, User
from ..schemas import CounterpartyIn, CounterpartyOut

router = APIRouter(prefix="/counterparties", tags=["counterparties"])


@router.get("", response_model=list[CounterpartyOut])
def list_counterparties(
    q: str | None = None,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = (
        select(Counterparty)
        .where(Counterparty.organization_id == user.organization_id)
        .order_by(Counterparty.id)
    )
    if q and q.strip():
        query = query.where(contains_any(db, [Counterparty.name, Counterparty.inn, Counterparty.phone, Counterparty.email], q))
    return db.scalars(paging.apply(db, query)).all()


@router.post("", response_model=CounterpartyOut, status_code=201)
def create_counterparty(
    payload: CounterpartyIn,
    user: User = Depends(require("contacts.write")),
    db: Session = Depends(get_db),
):
    item = Counterparty(organization_id=user.organization_id, **payload.model_dump())
    db.add(item)
    db.commit()
    return item


@router.get("/{counterparty_id}", response_model=CounterpartyOut)
def get_counterparty(
    counterparty_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    item = db.get(Counterparty, counterparty_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="counterparty_not_found")
    return item
