from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import storage
from ..biz_models import Contract, Purchase
from ..permissions import require
from ..deps import current_user, get_db
from ..crm_engine import ensure_default
from ..crm_models import Deal, DealEvent, Stage, Todo
from ..doc_models import Document, DocumentApproval, DocumentVersion
from ..fin_models import Payment
from ..models import Counterparty, Project, User
from ..schemas import ProjectOut

router = APIRouter(tags=["demo"])

DEMO_NAME = "Демо: жилой дом на Ленина"


def _counterparty(db: Session, org: int, name: str, kind: str) -> Counterparty:
    found = db.scalar(
        select(Counterparty).where(Counterparty.organization_id == org, Counterparty.name == name)
    )
    if found:
        return found
    item = Counterparty(organization_id=org, name=name, kind=kind)
    db.add(item)
    db.flush()
    return item


def _document(db, user, project, title, doc_type, status, contract=None, supplier=None,
              due_in_days=None, assignee=None, number="", amount=None):
    doc = Document(
        organization_id=user.organization_id,
        project_id=project.id,
        contract_id=contract.id if contract else None,
        counterparty_id=supplier.id if supplier else None,
        assignee_id=assignee.id if assignee else None,
        title=title,
        number=number,
        amount=amount,
        doc_type=doc_type,
        status=status,
        due_date=date.today() + timedelta(days=due_in_days) if due_in_days is not None else None,
        created_by=user.id,
        version=1,
    )
    db.add(doc)
    db.flush()
    text = f"Образец документа для демо-объекта.\n{title}\n"
    path = storage.save_bytes(user.organization_id, ".txt", text.encode("utf-8"))
    db.add(
        DocumentVersion(
            organization_id=user.organization_id,
            document_id=doc.id,
            version=1,
            filename=f"{title}.txt",
            stored_path=path,
            size=len(text.encode("utf-8")),
            uploaded_by=user.id,
        )
    )
    return doc


@router.post("/demo", response_model=ProjectOut)
def create_demo(user: User = Depends(require("demo.manage")), db: Session = Depends(get_db)):
    db.info["audit_off"] = True  # демо-данные в журнал не попадают
    org = user.organization_id
    existing = db.scalar(
        select(Project).where(Project.organization_id == org, Project.is_demo.is_(True))
    )
    if existing:
        return existing

    project = Project(
        organization_id=org,
        name=DEMO_NAME,
        address="Екатеринбург, ул. Ленина, 10",
        status="in_progress",
        is_demo=True,
        start_date=date.today() - timedelta(days=30),
    )
    db.add(project)
    db.flush()

    brick = _counterparty(db, org, "ООО Кирпичный завод", "supplier")
    builder = _counterparty(db, org, "ИП Сидоров, фундаментные работы", "contractor")

    foundation = Contract(
        organization_id=org, project_id=project.id, counterparty_id=builder.id,
        title="Договор подряда на фундамент", amount=1850000, status="signed",
    )
    supply = Contract(
        organization_id=org, project_id=project.id, counterparty_id=brick.id,
        title="Договор поставки кирпича", amount=640000, status="review",
    )
    db.add_all([foundation, supply])
    db.flush()

    _document(db, user, project, "Договор подряда на фундамент", "contract", "signed",
              contract=foundation, supplier=builder)
    _document(db, user, project, "Акт скрытых работ: армирование", "act", "in_review",
              contract=foundation, supplier=builder, due_in_days=3, assignee=user)
    concrete = _document(db, user, project, "Счёт на бетон М300", "invoice", "draft",
                         supplier=brick, due_in_days=-5, assignee=user, number="147", amount=212000)
    brick_invoice = _document(db, user, project, "Счёт на кирпич", "invoice", "signed",
                              supplier=brick, number="88", amount=168000)
    _document(db, user, project, "Накладная: кирпич, 5 паллет", "waybill", "signed",
              contract=supply, supplier=brick)

    for item, qty, unit, amount, status, supplier in (
        ("Кирпич облицовочный", 12000, "шт", 168000, "ordered", brick),
        ("Бетон М300", 40, "м³", 212000, "delivered", None),
        ("Арматура А500", 3, "т", 186000, "paid", None),
        ("Утеплитель 100 мм", 120, "м²", 96000, "request", None),
    ):
        db.add(
            Purchase(
                organization_id=org, project_id=project.id, item=item, quantity=qty,
                unit=unit, amount=amount, status=status,
                counterparty_id=supplier.id if supplier else None,
            )
        )
    ensure_default(db, org)
    from ..crm_models import Pipeline

    pipeline = db.scalar(select(Pipeline).where(Pipeline.organization_id == org).order_by(Pipeline.position, Pipeline.id))
    stages = {st.name: st for st in db.scalars(select(Stage).where(Stage.pipeline_id == pipeline.id))}
    for title, stage_name, amount, address, project_link in (
        ("Жилой дом на Ленина", "Объект в работе", 1850000, "Екатеринбург, ул. Ленина, 10", True),
        ("Дом 140 м², семья Ивановых", "Заявка", 0, "Берёзовский, участок 12", False),
        ("Баня из бруса, Петров", "Замер или осмотр", 950000, "Сысерть, СНТ Лесное", False),
        ("Коттедж Сидоровых", "Смета и КП", 4200000, "Екатеринбург, пос. Совхозный", False),
    ):
        deal = Deal(
            organization_id=org, pipeline_id=pipeline.id, stage_id=stages[stage_name].id, title=title,
            amount=amount, responsible_id=user.id, address=address, is_demo=True,
            project_id=project.id if project_link else None,
        )
        db.add(deal)
        db.flush()
        db.add(DealEvent(organization_id=org, deal_id=deal.id, user_id=user.id, kind="created",
                         text=f"Сделка создана на этапе «{stage_name}»", to_stage_id=stages[stage_name].id))
    db.add(
        Payment(
            organization_id=org, project_id=project.id, counterparty_id=brick.id,
            document_id=brick_invoice.id, match="auto", pay_date=date.today() - timedelta(days=2),
            amount=168000, direction="out", purpose="Оплата по счёту № 88 за кирпич",
            party_name=brick.name, doc_number="501", dedup_key="demo|1",
        )
    )
    db.commit()
    return project


@router.delete("/demo", status_code=204)
def delete_demo(user: User = Depends(require("demo.manage")), db: Session = Depends(get_db)):
    """Удаляет все демо-проекты и всё, что к ним привязано. Порядок важен для внешних ключей PostgreSQL."""
    db.info["audit_off"] = True
    org = user.organization_id
    project_ids = [p.id for p in db.scalars(select(Project).where(Project.organization_id == org, Project.is_demo.is_(True)))]
    if not project_ids:
        raise HTTPException(status_code=404, detail="demo_not_found")
    doc_ids = [d.id for d in db.scalars(select(Document).where(Document.project_id.in_(project_ids)))]
    deal_ids = [d.id for d in db.scalars(select(Deal).where(Deal.organization_id == org, Deal.is_demo.is_(True)))]

    db.execute(delete(Payment).where((Payment.project_id.in_(project_ids)) | (Payment.document_id.in_(doc_ids or [0]))))
    db.execute(delete(Todo).where((Todo.project_id.in_(project_ids)) | (Todo.deal_id.in_(deal_ids or [0]))))
    if deal_ids:
        db.execute(delete(DealEvent).where(DealEvent.deal_id.in_(deal_ids)))
        db.execute(delete(Deal).where(Deal.id.in_(deal_ids)))
    if doc_ids:
        db.execute(delete(DocumentApproval).where(DocumentApproval.document_id.in_(doc_ids)))
        db.execute(delete(DocumentVersion).where(DocumentVersion.document_id.in_(doc_ids)))
        db.execute(delete(Document).where(Document.id.in_(doc_ids)))
    db.execute(delete(Purchase).where(Purchase.project_id.in_(project_ids)))
    db.execute(delete(Contract).where(Contract.project_id.in_(project_ids)))
    db.execute(delete(Project).where(Project.id.in_(project_ids)))
    db.commit()
