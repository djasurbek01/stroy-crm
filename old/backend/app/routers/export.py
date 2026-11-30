"""Выгрузка данных для бухгалтера: Excel с тремя листами или CSV по одному разделу."""
import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..access import own_project
from ..biz_models import Contract, Purchase
from ..doc_models import Document
from ..permissions import require
from ..deps import current_user, get_db
from ..fin_models import Payment
from ..models import Counterparty, Project, User

router = APIRouter(tags=["export"])

CONTRACT_STATUS = {"draft": "Черновик", "review": "На согласовании", "signed": "Подписан", "closed": "Закрыт"}
PURCHASE_STATUS = {"request": "Нужно купить", "ordered": "Заказано", "delivered": "Привезли", "paid": "Оплачено"}
DIRECTION = {"out": "Расход", "in": "Приход"}
SHEETS = {"contracts": "Договоры", "invoices": "Счета", "purchases": "Закупки", "payments": "Платежи"}
PAY_STATUS = {"paid": "Оплачен", "partial": "Частично", "unpaid": "Не оплачен"}


def _safe(value):
    """Текст, начинающийся с = + - @, Excel принял бы за формулу. Экранируем."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _fmt_date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def build_tables(db: Session, org: int, project_id: int | None) -> dict[str, tuple[list[str], list[list]]]:
    projects = {p.id: p.name for p in db.scalars(select(Project).where(Project.organization_id == org))}
    parties = {
        c.id: c for c in db.scalars(select(Counterparty).where(Counterparty.organization_id == org))
    }

    def scoped(model):
        query = select(model).where(model.organization_id == org)
        if project_id is not None:
            query = query.where(model.project_id == project_id)
        return db.scalars(query.order_by(model.id)).all()

    contracts = []
    for c in scoped(Contract):
        party = parties.get(c.counterparty_id)
        contracts.append(
            [
                projects.get(c.project_id, ""),
                c.title,
                party.name if party else "",
                party.inn if party else "",
                float(c.amount),
                CONTRACT_STATUS.get(c.status, c.status),
                _fmt_date(c.due_date),
            ]
        )
    purchases = []
    for p in scoped(Purchase):
        party = parties.get(p.counterparty_id)
        purchases.append(
            [
                projects.get(p.project_id, ""),
                p.item,
                float(p.quantity),
                p.unit,
                float(p.amount),
                party.name if party else "",
                PURCHASE_STATUS.get(p.status, p.status),
            ]
        )
    pays = scoped(Payment)
    paid: dict[int, float] = {}
    for pay in pays:
        if pay.document_id:
            paid[pay.document_id] = paid.get(pay.document_id, 0.0) + float(pay.amount)
    invoice_docs = [
        d for d in scoped(Document) if d.doc_type == "invoice"
    ]
    invoices = []
    for d in invoice_docs:
        party = parties.get(d.counterparty_id)
        total = paid.get(d.id, 0.0)
        amount = float(d.amount) if d.amount is not None else None
        status = ""
        if amount is not None:
            status = PAY_STATUS["paid" if total >= amount - 0.01 else "partial" if total > 0 else "unpaid"]
        invoices.append(
            [
                projects.get(d.project_id, ""),
                d.number,
                d.title,
                party.name if party else "",
                party.inn if party else "",
                amount if amount is not None else "",
                total,
                status,
                _fmt_date(d.due_date),
            ]
        )
    docs_by_id = {d.id: d for d in invoice_docs}
    payments = []
    for pay in pays:
        party = parties.get(pay.counterparty_id)
        payments.append(
            [
                _fmt_date(pay.pay_date),
                projects.get(pay.project_id, "") if pay.project_id else "",
                party.name if party else pay.party_name,
                party.inn if party else pay.party_inn,
                DIRECTION.get(pay.direction, pay.direction),
                float(pay.amount),
                pay.purpose,
                pay.doc_number,
                (f"№{docs_by_id[pay.document_id].number} " if docs_by_id.get(pay.document_id) and docs_by_id[pay.document_id].number else "")
                + (docs_by_id[pay.document_id].title if docs_by_id.get(pay.document_id) else ""),
            ]
        )
    return {
        "contracts": (["Объект", "Договор", "Контрагент", "ИНН", "Сумма", "Статус", "Срок"], contracts),
        "invoices": (["Объект", "Номер", "Счёт", "Контрагент", "ИНН", "Сумма", "Оплачено", "Статус оплаты", "Срок"], invoices),
        "purchases": (["Объект", "Наименование", "Количество", "Ед. изм.", "Сумма", "Поставщик", "Статус"], purchases),
        "payments": (["Дата", "Объект", "Контрагент", "ИНН", "Направление", "Сумма", "Назначение", "Номер", "Счёт"], payments),
    }


def _scope(db: Session, user: User, project_id: int | None) -> None:
    if project_id is not None:
        own_project(db, user, project_id)


@router.get("/export.xlsx")
def export_xlsx(
    project_id: int | None = None,
    user: User = Depends(require("money.read")),
    db: Session = Depends(get_db),
):
    _scope(db, user, project_id)
    audit.log(db, user, "export", "export", project_id, "Выгрузка данных в Excel")
    db.commit()
    tables = build_tables(db, user.organization_id, project_id)
    workbook = Workbook()
    workbook.remove(workbook.active)
    for key, (header, rows) in tables.items():
        sheet = workbook.create_sheet(SHEETS[key])
        sheet.append(header)
        for row in rows:
            sheet.append([_safe(v) for v in row])
        for index, title in enumerate(header, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = max(14, len(title) + 4)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="stroy-export.xlsx"'},
    )


@router.get("/export/{kind}.csv")
def export_csv(
    kind: str,
    project_id: int | None = None,
    user: User = Depends(require("money.read")),
    db: Session = Depends(get_db),
):
    if kind not in SHEETS:
        raise HTTPException(status_code=404, detail="unknown_export")
    _scope(db, user, project_id)
    header, rows = build_tables(db, user.organization_id, project_id)[kind]
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow(
            [str(v).replace(".", ",") if isinstance(v, float) else _safe(v) for v in row]
        )
    return Response(
        ("﻿" + out.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="stroy-{kind}.csv"'},
    )
