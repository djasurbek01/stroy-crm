from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import storage, telegram
from ..access import check_contract, check_counterparty, check_user, own_project
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..doc_models import (
    DOC_TYPES,
    EXPENSE_CATEGORIES,
    OPEN_STATUSES,
    Document,
    DocumentApproval,
    DocumentVersion,
)
from ..doc_schemas import DecisionIn, DocumentDetail, DocumentOut
from ..fin_models import Payment
from ..models import Project, User

router = APIRouter(tags=["documents"])


def _own_document(db: Session, user: User, document_id: int) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="document_not_found")
    return doc


def _decorate(db: Session, docs: list[Document]) -> list[DocumentOut]:
    """Добавляет к документам сумму оплат и статус оплаты (по привязанным платежам)."""
    ids = [d.id for d in docs]
    paid: dict[int, Decimal] = {}
    if ids:
        rows = db.execute(
            select(Payment.document_id, func.sum(Payment.amount))
            .where(Payment.document_id.in_(ids))
            .group_by(Payment.document_id)
        )
        paid = {doc_id: Decimal(total) for doc_id, total in rows}
    out = []
    for doc in docs:
        item = DocumentOut.model_validate(doc)
        total = paid.get(doc.id, Decimal(0))
        item.paid_amount = float(total)
        if doc.amount is not None:
            item.pay_status = (
                "paid" if total >= doc.amount - Decimal("0.01") else "partial" if total > 0 else "unpaid"
            )
            if item.pay_status == "paid" and doc.doc_type == "invoice":
                item.overdue = False  # оплаченный счёт просроченным не считается
        out.append(item)
    return out


def _detail(db: Session, doc: Document) -> DocumentDetail:
    versions = db.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version)
    ).all()
    approvals = db.scalars(
        select(DocumentApproval)
        .where(DocumentApproval.document_id == doc.id)
        .order_by(DocumentApproval.id)
    ).all()
    base = _decorate(db, [doc])[0].model_dump()
    return DocumentDetail(
        **base,
        versions=[v for v in versions],
        approvals=[a for a in approvals],
    )


def _add_version(db: Session, user: User, doc: Document, upload: UploadFile) -> DocumentVersion:
    filename, stored_path, size = storage.save_upload(user.organization_id, upload)
    version = DocumentVersion(
        organization_id=user.organization_id,
        document_id=doc.id,
        version=doc.version,
        filename=filename,
        stored_path=stored_path,
        size=size,
        uploaded_by=user.id,
    )
    db.add(version)
    return version


@router.post("/projects/{project_id}/documents", response_model=DocumentOut, status_code=201)
def create_document(
    project_id: int,
    title: str = Form(..., min_length=1, max_length=300),
    doc_type: str = Form("other"),
    category: str = Form(""),
    counterparty_id: int | None = Form(None),
    assignee_id: int | None = Form(None),
    contract_id: int | None = Form(None),
    due_date: date | None = Form(None),
    number: str = Form("", max_length=50),
    amount: Decimal | None = Form(None, ge=0),
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    own_project(db, user, project_id)
    if doc_type not in DOC_TYPES:
        raise HTTPException(status_code=422, detail="bad_doc_type")
    if category and category not in EXPENSE_CATEGORIES:
        raise HTTPException(status_code=422, detail="bad_category")
    check_counterparty(db, user, counterparty_id)
    check_user(db, user, assignee_id)
    check_contract(db, user, contract_id)

    doc = Document(
        organization_id=user.organization_id,
        project_id=project_id,
        counterparty_id=counterparty_id,
        assignee_id=assignee_id,
        contract_id=contract_id,
        number=number.strip(),
        amount=amount,
        title=title,
        doc_type=doc_type,
        category=category if doc_type == "receipt" else "",
        due_date=due_date,
        created_by=user.id,
        version=1,
    )
    db.add(doc)
    db.flush()
    _add_version(db, user, doc, file)
    db.commit()
    return doc


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(
    project_id: int | None = None,
    doc_type: str | None = None,
    status: str | None = None,
    counterparty_id: int | None = None,
    contract_id: int | None = None,
    q: str | None = None,
    overdue: bool | None = None,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Document).where(Document.organization_id == user.organization_id)
    if project_id is not None:
        query = query.where(Document.project_id == project_id)
    if doc_type:
        query = query.where(Document.doc_type == doc_type)
    if status:
        query = query.where(Document.status == status)
    if counterparty_id is not None:
        query = query.where(Document.counterparty_id == counterparty_id)
    if contract_id is not None:
        query = query.where(Document.contract_id == contract_id)
    if overdue:
        query = query.where(
            Document.due_date < date.today(), Document.status.in_(OPEN_STATUSES)
        )
    if q and q.strip():
        query = query.where(contains_any(db, [Document.title, Document.number], q))
    docs = db.scalars(paging.apply(db, query.order_by(Document.id))).all()
    return _decorate(db, docs)


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(
    document_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return _detail(db, _own_document(db, user, document_id))


@router.get("/documents/{document_id}/download")
def download_document(
    document_id: int,
    version: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    doc = _own_document(db, user, document_id)
    wanted = version if version is not None else doc.version
    item = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == doc.id, DocumentVersion.version == wanted
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="version_not_found")
    path = storage.full_path(item.stored_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="file_missing")
    return FileResponse(path, filename=item.filename)


@router.post("/documents/{document_id}/versions", response_model=DocumentOut, status_code=201)
def add_version(
    document_id: int,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    doc = _own_document(db, user, document_id)
    if doc.status == "signed":
        raise HTTPException(status_code=409, detail="document_signed")
    doc.version += 1
    doc.status = "draft"
    _add_version(db, user, doc, file)
    db.commit()
    return doc


@router.post("/documents/{document_id}/submit", response_model=DocumentOut)
def submit_document(
    document_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    doc = _own_document(db, user, document_id)
    if doc.status != "draft":
        raise HTTPException(status_code=409, detail="not_a_draft")
    doc.status = "in_review"
    db.commit()
    if doc.assignee_id and doc.assignee_id != user.id:
        project = db.get(Project, doc.project_id)
        due = f", срок {doc.due_date.strftime('%d.%m.%Y')}" if doc.due_date else ""
        telegram.notify_users(
            db, [doc.assignee_id], f"На согласование: «{doc.title}» ({project.name}{due})"
        )
    return doc


@router.post("/documents/{document_id}/decision", response_model=DocumentOut)
def decide_document(
    document_id: int,
    payload: DecisionIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    doc = _own_document(db, user, document_id)
    if doc.status != "in_review":
        raise HTTPException(status_code=409, detail="not_in_review")
    if doc.assignee_id is not None and user.id != doc.assignee_id and user.role != "owner":
        raise HTTPException(status_code=403, detail="not_your_document")
    db.add(
        DocumentApproval(
            organization_id=user.organization_id,
            document_id=doc.id,
            user_id=user.id,
            decision=payload.decision,
            comment=payload.comment,
        )
    )
    doc.status = "signed" if payload.decision == "approved" else "rejected"
    db.commit()
    if doc.created_by != user.id:
        verdict = "согласован" if payload.decision == "approved" else "отклонён"
        note = f". {payload.comment}" if payload.comment else ""
        telegram.notify_users(db, [doc.created_by], f"Документ «{doc.title}» {verdict}{note}")
    return doc


@router.get("/tasks", response_model=list[DocumentOut])
def my_tasks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    docs = db.scalars(
        select(Document)
        .where(
            Document.organization_id == user.organization_id,
            Document.assignee_id == user.id,
            Document.status.in_(OPEN_STATUSES),
        )
        .order_by(Document.id)
    ).all()
    return [d for d in docs if d.status == "in_review" or d.overdue]
