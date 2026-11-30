from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..access import check_contract, check_counterparty, own_project
from ..biz_models import Purchase
from ..biz_schemas import ImportResult, PurchaseIn, PurchaseOut, PurchasePatch
from ..permissions import require
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..excel_import import read_rows
from ..models import Counterparty, User

router = APIRouter(tags=["purchases"])


def _own_purchase(db: Session, user: User, purchase_id: int) -> Purchase:
    item = db.get(Purchase, purchase_id)
    if item is None or item.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="purchase_not_found")
    return item


@router.post("/projects/{project_id}/purchases", response_model=PurchaseOut, status_code=201)
def create_purchase(
    project_id: int,
    payload: PurchaseIn,
    user: User = Depends(require("purchases.write")),
    db: Session = Depends(get_db),
):
    own_project(db, user, project_id)
    check_counterparty(db, user, payload.counterparty_id)
    check_contract(db, user, payload.contract_id)
    item = Purchase(
        organization_id=user.organization_id, project_id=project_id, **payload.model_dump()
    )
    db.add(item)
    db.commit()
    return item


@router.get("/purchases", response_model=list[PurchaseOut])
def list_purchases(
    project_id: int | None = None,
    status: str | None = None,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Purchase).where(Purchase.organization_id == user.organization_id)
    if project_id is not None:
        query = query.where(Purchase.project_id == project_id)
    if status:
        query = query.where(Purchase.status == status)
    return db.scalars(paging.apply(db, query.order_by(Purchase.id))).all()


@router.patch("/purchases/{purchase_id}", response_model=PurchaseOut)
def patch_purchase(
    purchase_id: int,
    payload: PurchasePatch,
    user: User = Depends(require("purchases.write")),
    db: Session = Depends(get_db),
):
    item = _own_purchase(db, user, purchase_id)
    changes = payload.model_dump(exclude_unset=True)
    check_counterparty(db, user, changes.get("counterparty_id"))
    check_contract(db, user, changes.get("contract_id"))
    for field, value in changes.items():
        setattr(item, field, value)
    db.commit()
    return item


@router.post("/projects/{project_id}/purchases/import", response_model=ImportResult)
def import_purchases(
    project_id: int,
    dry_run: bool = False,
    file: UploadFile = File(...),
    user: User = Depends(require("purchases.write")),
    db: Session = Depends(get_db),
):
    own_project(db, user, project_id)
    data = file.file.read(config.MAX_FILE_BYTES + 1)
    if len(data) > config.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file_too_large")
    columns, rows, skipped = read_rows(data)

    created = 0
    if not dry_run:
        suppliers: dict[str, int] = {
            c.name.casefold(): c.id
            for c in db.scalars(
                select(Counterparty).where(Counterparty.organization_id == user.organization_id)
            )
        }
        for row in rows:
            supplier_id = None
            name = row["supplier"]
            if name:
                supplier_id = suppliers.get(name.casefold())
                if supplier_id is None:
                    supplier = Counterparty(
                        organization_id=user.organization_id, name=name, kind="supplier"
                    )
                    db.add(supplier)
                    db.flush()
                    supplier_id = suppliers[name.casefold()] = supplier.id
            db.add(
                Purchase(
                    organization_id=user.organization_id,
                    project_id=project_id,
                    counterparty_id=supplier_id,
                    item=row["item"],
                    quantity=row["quantity"],
                    unit=row["unit"],
                    amount=row["amount"],
                )
            )
            created += 1
        db.commit()

    return ImportResult(
        columns={key: str(index) for key, index in columns.items()},
        rows=len(rows),
        created=created,
        skipped=skipped,
        preview=rows[:5],
        dry_run=dry_run,
    )
