from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, telegram
from ..access import check_counterparty, own_project
from ..bank_import import decode_text, parse_1c, parse_csv, parse_xlsx
from ..biz_models import Contract, Purchase
from ..permissions import require
from .. import audit
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..doc_models import Document
from ..fin_models import Payment
from ..fin_schemas import PaymentImportOut, PaymentOut, PaymentPatch
from ..matching import pick_invoice
from ..models import Counterparty, User

router = APIRouter(tags=["payments"])


def _project_hints(db: Session, org: int) -> dict[int, set[int]]:
    """Для каждого контрагента: в каких объектах у него есть договоры или закупки."""
    hints: dict[int, set[int]] = defaultdict(set)
    for model in (Contract, Purchase):
        for cid, pid in db.execute(
            select(model.counterparty_id, model.project_id).where(
                model.organization_id == org, model.counterparty_id.is_not(None)
            )
        ):
            hints[cid].add(pid)
    return hints


def _invoices(db: Session, org: int) -> list[Document]:
    return list(
        db.scalars(
            select(Document).where(
                Document.organization_id == org,
                Document.doc_type == "invoice",
                Document.amount.is_not(None),
                Document.status != "rejected",
            )
        )
    )


def _paid(db: Session, org: int) -> dict[int, Decimal]:
    rows = db.execute(
        select(Payment.document_id, func.sum(Payment.amount))
        .where(Payment.organization_id == org, Payment.document_id.is_not(None))
        .group_by(Payment.document_id)
    )
    return {doc_id: Decimal(total) for doc_id, total in rows}


def _link(payment: Payment, doc: Document, how: str) -> None:
    payment.document_id = doc.id
    payment.match = how
    payment.project_id = doc.project_id
    if payment.counterparty_id is None:
        payment.counterparty_id = doc.counterparty_id


def _notify_paid(db: Session, linked: list[tuple[Payment, Document]]) -> None:
    for payment, doc in linked:
        verb = "Оплачено по счёту" if payment.direction == "out" else "Получена оплата по счёту"
        label = f"№{doc.number} " if doc.number else ""
        text = f"{verb} {label}«{doc.title}»: {float(payment.amount):,.2f} ₽".replace(",", " ")
        telegram.notify_users(db, [doc.created_by, doc.assignee_id], text)


@router.post("/payments/import", response_model=PaymentImportOut)
def import_payments(
    dry_run: bool = False,
    file: UploadFile = File(...),
    user: User = Depends(require("money.write")),
    db: Session = Depends(get_db),
):
    data = file.file.read(config.MAX_FILE_BYTES + 1)
    if len(data) > config.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file_too_large")
    if not data:
        raise HTTPException(status_code=422, detail="file_empty")
    name = (file.filename or "").lower()
    if name.endswith(".xlsx"):
        account, rows, skipped = parse_xlsx(data)
    elif name.endswith(".csv"):
        account, rows, skipped = parse_csv(decode_text(data))
    elif name.endswith((".txt", ".1c")):
        account, rows, skipped = parse_1c(decode_text(data))
    else:
        raise HTTPException(status_code=422, detail="file_type_not_allowed")

    org = user.organization_id
    by_inn = {
        c.inn: c
        for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org))
        if c.inn
    }
    hints = _project_hints(db, org)
    invoices = _invoices(db, org)
    paid = _paid(db, org)
    existing = set(db.scalars(select(Payment.dedup_key).where(Payment.organization_id == org)))

    seen: dict[str, int] = defaultdict(int)
    new_payments: list[Payment] = []
    linked: list[tuple[Payment, Document]] = []
    duplicates = 0
    for row in rows:
        base = f"{row['pay_date']}|{row['direction']}|{row['amount']}|{row['doc_number']}|{row['party_inn']}"
        key = f"{base}|{seen[base]}"
        seen[base] += 1
        if key in existing:
            duplicates += 1
            continue
        counterparty = by_inn.get(row["party_inn"]) if row["party_inn"] else None
        projects = hints.get(counterparty.id, set()) if counterparty else set()
        payment = Payment(
            organization_id=org,
            project_id=next(iter(projects)) if len(projects) == 1 else None,
            counterparty_id=counterparty.id if counterparty else None,
            dedup_key=key,
            **row,
        )
        doc = pick_invoice(row["amount"], payment.counterparty_id, row["purpose"], invoices, paid)
        if doc is not None:
            _link(payment, doc, "auto")
            paid[doc.id] = paid.get(doc.id, Decimal(0)) + row["amount"]
            linked.append((payment, doc))
        new_payments.append(payment)

    created = 0
    if not dry_run:
        db.add_all(new_payments)
        audit.log(db, user, "import", "payment", None, f"Загружена выписка: платежей {len(new_payments)}, привязано к счетам {len(linked)}", count=len(new_payments), invoices=len(linked))
        db.commit()
        created = len(new_payments)
        _notify_paid(db, linked)

    preview = [
        {
            "pay_date": p.pay_date.isoformat(),
            "amount": float(p.amount),
            "direction": p.direction,
            "party_name": p.party_name,
            "purpose": p.purpose,
            "project_id": p.project_id,
            "invoice": bool(p.document_id),
        }
        for p in new_payments[:5]
    ]
    return PaymentImportOut(
        account=account,
        rows=len(rows),
        new=len(new_payments),
        duplicates=duplicates,
        matched=sum(1 for p in new_payments if p.project_id is not None),
        invoices=len(linked),
        skipped=skipped,
        created=created,
        preview=preview,
        dry_run=dry_run,
    )


@router.post("/payments/rematch")
def rematch(user: User = Depends(require("money.write")), db: Session = Depends(get_db)):
    """Повторная сверка: после добавления счетов привязывает ранее загруженные платежи."""
    org = user.organization_id
    invoices = _invoices(db, org)
    paid = _paid(db, org)
    pending = db.scalars(
        select(Payment)
        .where(Payment.organization_id == org, Payment.document_id.is_(None))
        .order_by(Payment.pay_date, Payment.id)
    ).all()
    linked: list[tuple[Payment, Document]] = []
    for payment in pending:
        doc = pick_invoice(payment.amount, payment.counterparty_id, payment.purpose, invoices, paid)
        if doc is not None:
            _link(payment, doc, "auto")
            paid[doc.id] = paid.get(doc.id, Decimal(0)) + payment.amount
            linked.append((payment, doc))
    db.commit()
    _notify_paid(db, linked)
    return {"matched": len(linked), "checked": len(pending)}


@router.get("/payments", response_model=list[PaymentOut])
def list_payments(
    project_id: int | None = None,
    document_id: int | None = None,
    unassigned: bool = False,
    paging: Paging = Depends(),
    user: User = Depends(require("money.read")),
    db: Session = Depends(get_db),
):
    query = select(Payment).where(Payment.organization_id == user.organization_id)
    if project_id is not None:
        query = query.where(Payment.project_id == project_id)
    if document_id is not None:
        query = query.where(Payment.document_id == document_id)
    if unassigned:
        query = query.where(Payment.project_id.is_(None))
    return db.scalars(paging.apply(db, query.order_by(Payment.pay_date.desc(), Payment.id.desc()))).all()


@router.patch("/payments/{payment_id}", response_model=PaymentOut)
def patch_payment(
    payment_id: int,
    payload: PaymentPatch,
    user: User = Depends(require("money.write")),
    db: Session = Depends(get_db),
):
    payment = db.get(Payment, payment_id)
    if payment is None or payment.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="payment_not_found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("project_id") is not None:
        own_project(db, user, changes["project_id"])
    check_counterparty(db, user, changes.get("counterparty_id"))
    if "document_id" in changes:
        doc_id = changes.pop("document_id")
        if doc_id is None:
            payment.document_id = None
            payment.match = ""
        else:
            doc = db.get(Document, doc_id)
            if doc is None or doc.organization_id != user.organization_id:
                raise HTTPException(status_code=404, detail="document_not_found")
            _link(payment, doc, "manual")
    for field, value in changes.items():
        setattr(payment, field, value)
    db.commit()
    return payment
