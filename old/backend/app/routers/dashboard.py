from collections import defaultdict

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..biz_models import Contract, Purchase
from ..biz_schemas import DashboardItem
from ..deps import current_user, get_db
from ..doc_models import Document
from ..models import Project, User

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=list[DashboardItem])
def dashboard(user: User = Depends(current_user), db: Session = Depends(get_db)):
    org = user.organization_id
    projects = db.scalars(
        select(Project).where(Project.organization_id == org).order_by(Project.id)
    ).all()
    docs: dict[int, list[Document]] = defaultdict(list)
    for doc in db.scalars(select(Document).where(Document.organization_id == org)):
        docs[doc.project_id].append(doc)
    open_purchases: dict[int, int] = defaultdict(int)
    for purchase in db.scalars(select(Purchase).where(Purchase.organization_id == org)):
        if purchase.status != "paid":
            open_purchases[purchase.project_id] += 1
    contracts: dict[int, int] = defaultdict(int)
    for contract in db.scalars(select(Contract).where(Contract.organization_id == org)):
        contracts[contract.project_id] += 1

    return [
        DashboardItem(
            project_id=p.id,
            name=p.name,
            address=p.address,
            status=p.status,
            documents=len(docs[p.id]),
            in_review=sum(1 for d in docs[p.id] if d.status == "in_review"),
            overdue=sum(1 for d in docs[p.id] if d.overdue),
            purchases_open=open_purchases[p.id],
            contracts=contracts[p.id],
        )
        for p in projects
    ]
