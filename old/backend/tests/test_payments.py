import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.doc_models import Document
from app.matching import number_in_purpose, pick_invoice
from tests.helpers import register, upload_document


def statement(*docs, account="40702810000000000001"):
    """Собирает файл в формате 1CClientBankExchange."""
    lines = ["1CClientBankExchange", "ВерсияФормата=1.02", "Кодировка=Windows",
             "СекцияРасчСчет", f"РасчСчет={account}", "КонецРасчСчета"]
    for d in docs:
        lines.append("СекцияДокумент=Платежное поручение")
        lines += [f"{k}={v}" for k, v in d.items()]
        lines.append("КонецДокумента")
    lines.append("КонецФайла")
    return "\r\n".join(lines).encode("cp1251")


def out_doc(amount, inn="6600000001", purpose="", number="1", when="10.10.2026", name="ООО Кирпич", account="40702810000000000001"):
    return {"Номер": number, "Дата": when, "Сумма": amount, "ПлательщикСчет": account,
            "ПолучательИНН": inn, "Получатель1": name, "ДатаСписано": when, "НазначениеПлатежа": purpose}


def in_doc(amount, inn="6600000009", purpose="", number="2", when="11.10.2026", name="ООО Заказчик"):
    return {"Номер": number, "Дата": when, "Сумма": amount, "ПлательщикСчет": "40702810999999999999",
            "ПлательщикИНН": inn, "Плательщик1": name, "ДатаПоступило": when, "НазначениеПлатежа": purpose}


def upload(client, content, filename="vypiska.txt", dry_run=False):
    return client.post(
        "/payments/import",
        params={"dry_run": str(dry_run).lower()},
        files={"file": (filename, content, "application/octet-stream")},
    )


@pytest.fixture()
def setup(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Кирпич", "inn": "6600000001"}).json()["id"]
    return project, party


# --- чистая логика сверки ---

def test_number_needs_context_not_dates():
    assert number_in_purpose("147", "Оплата по счёту № 147 от 01.10.2026")
    assert number_in_purpose("147", "сч.147")
    assert number_in_purpose("147", "СЧЕТ 147 за бетон")
    assert not number_in_purpose("10", "Оплата за бетон от 01.10.2026")
    assert not number_in_purpose("147", "Оплата по счёту № 1470")
    assert not number_in_purpose("", "счёт № 1")


def make_doc(id, number, amount, party=None):
    return Document(id=id, organization_id=1, project_id=1, counterparty_id=party, title=f"Счёт {number}",
                    number=number, amount=Decimal(amount), doc_type="invoice", created_by=1, version=1)


def test_pick_invoice_rules():
    d1, d2 = make_doc(1, "10", "1000", party=5), make_doc(2, "11", "1000", party=5)
    paid = {}
    # номер и сумма
    assert pick_invoice(Decimal("1000"), None, "по счёту № 11", [d1, d2], paid) is d2
    # номер и контрагент, сумма другая, но не больше остатка: частичная оплата
    assert pick_invoice(Decimal("400"), 5, "по счёту № 10", [d1, d2], paid) is d1
    # без номера: контрагент и сумма совпали, но счетов два одинаковых, значит неоднозначно
    assert pick_invoice(Decimal("1000"), 5, "оплата", [d1, d2], paid) is None
    # без номера, счёт один
    assert pick_invoice(Decimal("1000"), 5, "оплата", [d1], paid) is d1
    # без номера и без контрагента нельзя гадать по одной сумме
    assert pick_invoice(Decimal("1000"), None, "оплата", [d1], paid) is None
    # переплата не привязывается
    assert pick_invoice(Decimal("1500"), 5, "по счёту № 10", [d1], paid) is None
    # уже оплаченный счёт не подходит
    assert pick_invoice(Decimal("1000"), 5, "по счёту № 10", [d1], {1: Decimal("1000")}) is None


# --- загрузка выписки ---

def test_import_1c_creates_payments_and_assigns_by_inn(client, setup):
    project, party = setup
    client.post(f"/projects/{project}/contracts", json={"title": "Поставка", "counterparty_id": party})
    result = upload(client, statement(out_doc("168000.50", purpose="За кирпич"), in_doc("500000", purpose="Аванс")))
    assert result.status_code == 200
    body = result.json()
    assert (body["rows"], body["created"], body["duplicates"], body["matched"]) == (2, 2, 0, 1)
    assert body["account"] == "40702810000000000001"

    payments = client.get("/payments").json()
    out = next(p for p in payments if p["direction"] == "out")
    assert out["amount"] == 168000.5
    assert out["project_id"] == project and out["counterparty_id"] == party
    incoming = next(p for p in payments if p["direction"] == "in")
    assert incoming["project_id"] is None
    assert [p["id"] for p in client.get("/payments", params={"unassigned": "true"}).json()] == [incoming["id"]]


def test_reimport_does_not_duplicate_but_same_day_twins_are_kept(client, setup):
    twins = [out_doc("100", number="7"), out_doc("100", number="7")]
    first = upload(client, statement(*twins)).json()
    assert first["created"] == 2
    again = upload(client, statement(*twins)).json()
    assert (again["created"], again["duplicates"]) == (0, 2)
    assert len(client.get("/payments").json()) == 2


def test_dry_run_changes_nothing(client, setup):
    result = upload(client, statement(out_doc("100")), dry_run=True).json()
    assert result["dry_run"] is True and result["new"] == 1 and result["created"] == 0
    assert client.get("/payments").json() == []


def test_import_errors(client, setup):
    assert upload(client, b"hello", "x.txt").status_code == 422
    assert upload(client, statement(out_doc("1")), "x.exe").status_code == 422
    assert upload(client, b"", "x.txt").status_code == 422
    bad = statement(out_doc("abc"), out_doc("50", when="не дата"))
    body = upload(client, bad).json()
    assert body["rows"] == 0 and body["skipped"] == 2


def test_import_xlsx_statement(client, setup):
    wb = Workbook()
    ws = wb.active
    ws.append(["Дата", "Сумма", "ИНН", "Контрагент", "Назначение", "Номер"])
    ws.append(["12.10.2026", -25000, "6600000001", "ООО Кирпич", "Аванс", "9"])
    ws.append([date(2026, 10, 13), 70000, "", "ООО Заказчик", "Оплата по акту", "10"])
    buf = io.BytesIO()
    wb.save(buf)
    body = upload(client, buf.getvalue(), "vypiska.xlsx").json()
    assert body["created"] == 2
    directions = {p["doc_number"]: p["direction"] for p in client.get("/payments").json()}
    assert directions == {"9": "out", "10": "in"}


# --- автосверка со счетами ---

def test_payment_auto_links_to_invoice_and_marks_it_paid(client, setup):
    project, party = setup
    invoice = upload_document(
        client, project, title="Счёт на бетон", doc_type="invoice", number="147", amount="212000",
        counterparty_id=party, due_date="2020-01-01",
    ).json()
    assert invoice["overdue"] is True
    other = upload_document(
        client, project, title="Счёт на песок", doc_type="invoice", number="148", amount="30000", counterparty_id=party
    ).json()

    result = upload(client, statement(out_doc("212000", purpose="Оплата по счёту № 147 от 01.10.2026"))).json()
    assert result["invoices"] == 1

    payment = client.get("/payments").json()[0]
    assert payment["document_id"] == invoice["id"] and payment["match"] == "auto"
    assert payment["project_id"] == project

    docs = {d["id"]: d for d in client.get("/documents").json()}
    assert docs[invoice["id"]]["pay_status"] == "paid" and docs[invoice["id"]]["paid_amount"] == 212000
    assert docs[invoice["id"]]["overdue"] is False
    assert docs[other["id"]]["pay_status"] == "unpaid"
    detail = client.get(f"/documents/{invoice['id']}").json()
    assert detail["pay_status"] == "paid" and detail["amount"] == 212000 and detail["number"] == "147"


def test_partial_payments_then_full(client, setup):
    project, party = setup
    invoice = upload_document(
        client, project, title="Счёт", doc_type="invoice", number="50", amount="1000", counterparty_id=party
    ).json()
    upload(client, statement(out_doc("400", purpose="по счёту № 50", number="1")))
    doc = client.get(f"/documents/{invoice['id']}").json()
    assert doc["pay_status"] == "partial" and doc["paid_amount"] == 400
    upload(client, statement(out_doc("600", purpose="по счёту № 50", number="2")))
    assert client.get(f"/documents/{invoice['id']}").json()["pay_status"] == "paid"
    # лишний платёж на уже оплаченный счёт не привязывается
    extra = upload(client, statement(out_doc("100", purpose="по счёту № 50", number="3"))).json()
    assert extra["invoices"] == 0


def test_ambiguous_payment_stays_for_manual_review_and_can_be_linked(client, setup):
    project, party = setup
    a = upload_document(client, project, title="Счёт А", doc_type="invoice", number="1", amount="500", counterparty_id=party).json()
    upload_document(client, project, title="Счёт Б", doc_type="invoice", number="2", amount="500", counterparty_id=party)
    upload(client, statement(out_doc("500", purpose="оплата")))
    payment = client.get("/payments").json()[0]
    assert payment["document_id"] is None

    linked = client.patch(f"/payments/{payment['id']}", json={"document_id": a["id"]})
    assert linked.status_code == 200
    assert linked.json()["document_id"] == a["id"] and linked.json()["match"] == "manual"
    assert client.get(f"/documents/{a['id']}").json()["pay_status"] == "paid"

    unlinked = client.patch(f"/payments/{payment['id']}", json={"document_id": None})
    assert unlinked.json()["document_id"] is None and unlinked.json()["match"] == ""


def test_rematch_after_invoice_added_later(client, setup):
    project, party = setup
    upload(client, statement(out_doc("750", purpose="Оплата по счёту № 77")))
    assert client.get("/payments").json()[0]["document_id"] is None
    upload_document(client, project, title="Счёт 77", doc_type="invoice", number="77", amount="750", counterparty_id=party)
    assert client.post("/payments/rematch").json() == {"matched": 1, "checked": 1}
    assert client.get("/payments").json()[0]["document_id"] is not None
    assert client.post("/payments/rematch").json() == {"matched": 0, "checked": 0}


def test_search_documents_by_invoice_number(client, setup):
    project, party = setup
    upload_document(client, project, title="Счёт на бетон", doc_type="invoice", number="9001", amount="1")
    upload_document(client, project, title="Другое")
    assert [d["title"] for d in client.get("/documents", params={"q": "9001"}).json()] == ["Счёт на бетон"]


def test_negative_invoice_amount_rejected(client, setup):
    project, _ = setup
    assert upload_document(client, project, doc_type="invoice", amount="-5").status_code == 422


# --- чужие данные ---

def test_payments_isolated_between_orgs(client, setup, make_client):
    project, party = setup
    inv = upload_document(client, project, title="Счёт", doc_type="invoice", number="5", amount="100", counterparty_id=party).json()
    upload(client, statement(out_doc("100", purpose="по счёту № 5")))
    payment_id = client.get("/payments").json()[0]["id"]

    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/payments").json() == []
    assert other.patch(f"/payments/{payment_id}", json={"project_id": project}).status_code == 404
    mine = upload(other, statement(out_doc("100", number="9", purpose="по счёту № 5"))).json()
    assert mine["invoices"] == 0
    other_payment = other.get("/payments").json()[0]
    assert other.patch(f"/payments/{other_payment['id']}", json={"document_id": inv["id"]}).status_code == 404
    assert other.patch(f"/payments/{other_payment['id']}", json={"project_id": project}).status_code == 404
