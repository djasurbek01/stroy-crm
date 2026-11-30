"""Траты по объектам: чеки, разложенные по статьям. Чеки без суммы или статьи видны отдельно, чтобы ничего не потерялось."""
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_db
from ..doc_models import EXPENSE_CATEGORIES, Document
from ..models import Project, User
from ..permissions import require

router = APIRouter(prefix="/expenses", tags=["expenses"])


@router.get("/summary")
def summary(user: User = Depends(require("money.read")), db: Session = Depends(get_db)):
    org = user.organization_id
    projects = {p.id: p.name for p in db.scalars(select(Project).where(Project.organization_id == org))}
    receipts = db.scalars(
        select(Document).where(Document.organization_id == org, Document.doc_type == "receipt", Document.status != "rejected")
    ).all()

    rows: dict[int, dict] = {}
    for doc in receipts:
        row = rows.setdefault(
            doc.project_id,
            {"project_id": doc.project_id, "name": projects.get(doc.project_id, ""), "total": Decimal(0), "count": 0,
             "no_amount": 0, "no_category": 0, "by_category": {c: Decimal(0) for c in EXPENSE_CATEGORIES}},
        )
        row["count"] += 1
        if doc.amount is None:
            row["no_amount"] += 1
            continue
        row["total"] += doc.amount
        if doc.category in EXPENSE_CATEGORIES:
            row["by_category"][doc.category] += doc.amount
        else:
            row["no_category"] += 1
            row["by_category"]["other"] += doc.amount

    items = sorted(rows.values(), key=lambda r: r["total"], reverse=True)
    for row in items:
        row["total"] = float(row["total"])
        row["by_category"] = {k: float(v) for k, v in row["by_category"].items() if v}
    return {"projects": items, "total": sum(r["total"] for r in items), "unresolved": sum(r["no_amount"] + r["no_category"] for r in items)}
