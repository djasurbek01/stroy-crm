import io

import pytest
from openpyxl import Workbook

from tests.helpers import add_colleague, login, register, upload_document


@pytest.fixture()
def project_id(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Ленина"}).json()["id"]


def make_xlsx(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def import_file(client, project_id, content, dry_run=False):
    return client.post(
        f"/projects/{project_id}/purchases/import",
        params={"dry_run": str(dry_run).lower()},
        files={"file": ("zakupki.xlsx", content, "application/octet-stream")},
    )


# --- команда ---

def test_owner_adds_team_member_who_can_login(client, make_client):
    register(client)
    response = client.post(
        "/team",
        json={"email": "p@x.ru", "name": "Пётр", "password": "secret123", "role": "foreman"},
    )
    assert response.status_code == 201
    assert response.json()["role"] == "foreman"
    assert [m["email"] for m in client.get("/team").json()] == ["a@x.ru", "p@x.ru"]

    member = make_client()
    assert login(member, "p@x.ru").status_code == 200
    assert member.get("/auth/me").json()["organization_id"] == client.get("/auth/me").json()["organization_id"]


def test_only_owner_adds_members(client, session_factory, make_client):
    register(client)
    add_colleague(session_factory, role="foreman")
    foreman = make_client()
    login(foreman, "b@x.ru")
    response = foreman.post(
        "/team", json={"email": "n@x.ru", "name": "Новый", "password": "secret123", "role": "buyer"}
    )
    assert response.status_code == 403


def test_team_limit_on_start_plan(client):
    register(client)
    for i in range(4):
        ok = client.post(
            "/team", json={"email": f"u{i}@x.ru", "name": f"У{i}", "password": "secret123"}
        )
        assert ok.status_code == 201
    blocked = client.post(
        "/team", json={"email": "u9@x.ru", "name": "Лишний", "password": "secret123"}
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "user_limit_reached"


def test_team_duplicate_email(client):
    register(client)
    response = client.post(
        "/team", json={"email": "a@x.ru", "name": "Дубль", "password": "secret123"}
    )
    assert response.status_code == 409


# --- договоры ---

def test_contract_crud_and_document_link(client, project_id):
    cid = client.post("/counterparties", json={"name": "ООО Кирпич"}).json()["id"]
    created = client.post(
        f"/projects/{project_id}/contracts",
        json={"title": "Поставка кирпича", "amount": 640000.5, "counterparty_id": cid},
    )
    assert created.status_code == 201
    contract = created.json()
    assert contract["status"] == "draft"
    assert contract["amount"] == 640000.5

    patched = client.patch(f"/contracts/{contract['id']}", json={"status": "signed"})
    assert patched.json()["status"] == "signed"
    assert client.get("/contracts", params={"project_id": project_id, "status": "signed"}).json()[0]["id"] == contract["id"]

    doc = upload_document(client, project_id, contract_id=contract["id"])
    assert doc.status_code == 201
    assert doc.json()["contract_id"] == contract["id"]
    linked = client.get("/documents", params={"contract_id": contract["id"]}).json()
    assert len(linked) == 1


def test_contract_validation(client, project_id):
    assert client.post(f"/projects/{project_id}/contracts", json={"title": "X", "amount": -1}).status_code == 422
    assert client.post(f"/projects/{project_id}/contracts", json={"title": "X", "status": "bogus"}).status_code == 422
    assert client.post("/projects/999/contracts", json={"title": "X"}).status_code == 404
    assert upload_document(client, project_id, contract_id=999).status_code == 404


# --- закупки ---

def test_purchase_flow(client, project_id):
    created = client.post(
        f"/projects/{project_id}/purchases",
        json={"item": "Арматура А500", "quantity": 3, "unit": "т", "amount": 186000},
    )
    assert created.status_code == 201
    purchase = created.json()
    assert purchase["status"] == "request"

    for status in ("ordered", "delivered", "paid"):
        step = client.patch(f"/purchases/{purchase['id']}", json={"status": status})
        assert step.json()["status"] == status
    assert client.get("/purchases", params={"status": "paid"}).json()[0]["item"] == "Арматура А500"
    assert client.get("/purchases", params={"status": "request"}).json() == []


def test_purchase_validation(client, project_id):
    assert client.post(f"/projects/{project_id}/purchases", json={"item": "X", "quantity": 0}).status_code == 422
    assert client.post(f"/projects/{project_id}/purchases", json={"item": "X", "status": "bogus"}).status_code == 422


# --- импорт из Excel ---

def test_import_creates_purchases_and_suppliers(client, project_id):
    content = make_xlsx(
        [
            ["Поставщик", "Наименование", "Кол-во", "Ед.", "Сумма"],
            ["ООО Кирпич", "Кирпич облицовочный", 12000, "шт", "168 000,50"],
            ["ООО Кирпич", "Кирпич рядовой", 5000, "шт", 40000],
            [None, "Песок", "10", "т", None],
            [None, None, None, None, None],
            ["ООО Пропуск", None, 1, "шт", 5],
        ]
    )
    result = import_file(client, project_id, content)
    assert result.status_code == 200
    body = result.json()
    assert body["rows"] == 3
    assert body["created"] == 3
    assert body["skipped"] == 1

    purchases = client.get("/purchases", params={"project_id": project_id}).json()
    assert [p["item"] for p in purchases] == ["Кирпич облицовочный", "Кирпич рядовой", "Песок"]
    assert purchases[0]["amount"] == 168000.5
    assert purchases[2]["quantity"] == 10
    assert purchases[2]["counterparty_id"] is None

    suppliers = client.get("/counterparties").json()
    assert [s["name"] for s in suppliers] == ["ООО Кирпич"]
    assert purchases[0]["counterparty_id"] == purchases[1]["counterparty_id"] == suppliers[0]["id"]


def test_import_dry_run_creates_nothing(client, project_id):
    content = make_xlsx([["Материал", "Количество"], ["Цемент", 20]])
    result = import_file(client, project_id, content, dry_run=True)
    assert result.status_code == 200
    body = result.json()
    assert body["dry_run"] is True
    assert body["created"] == 0
    assert body["preview"][0]["item"] == "Цемент"
    assert client.get("/purchases").json() == []


def test_import_errors(client, project_id):
    assert import_file(client, project_id, b"not excel").status_code == 422
    no_item = make_xlsx([["Колонка1", "Колонка2"], [1, 2]])
    response = import_file(client, project_id, no_item)
    assert response.status_code == 422
    assert response.json()["detail"] == "no_item_column"
    assert import_file(client, 999, make_xlsx([["Наименование"], ["X"]])).status_code == 404


# --- демо и сводка ---

def test_demo_project_content_and_dashboard(client):
    register(client)
    demo = client.post("/demo")
    assert demo.status_code == 200
    project = demo.json()
    assert project["is_demo"] is True
    assert client.post("/demo").json()["id"] == project["id"]

    docs = client.get("/documents", params={"project_id": project["id"]}).json()
    assert len(docs) == 5
    first = client.get(f"/documents/{docs[0]['id']}/download")
    assert first.status_code == 200
    assert len(client.get("/purchases", params={"project_id": project["id"]}).json()) == 4
    assert len(client.get("/contracts", params={"project_id": project["id"]}).json()) == 2
    payments = client.get("/payments", params={"project_id": project["id"]}).json()
    assert len(payments) == 1 and payments[0]["match"] == "auto"
    paid_invoice = next(d for d in docs if d["number"] == "88")
    assert paid_invoice["pay_status"] == "paid"

    dash = client.get("/dashboard").json()
    assert dash[0]["documents"] == 5
    assert dash[0]["in_review"] == 1
    assert dash[0]["overdue"] == 1
    assert dash[0]["purchases_open"] == 3
    assert dash[0]["contracts"] == 2

    assert len(client.get("/tasks").json()) == 2


def test_demo_does_not_count_toward_plan_limit(client):
    register(client)
    client.post("/demo")
    for i in range(3):
        assert client.post("/projects", json={"name": f"Реальный {i}"}).status_code == 201
    assert client.post("/projects", json={"name": "Четвёртый"}).status_code == 403


def test_demo_can_be_deleted(client):
    register(client)
    assert client.delete("/demo").status_code == 404
    project_id = client.post("/demo").json()["id"]
    assert client.delete("/demo").status_code == 204
    assert client.get(f"/projects/{project_id}").status_code == 404
    assert client.get("/documents").json() == []
    assert client.get("/purchases").json() == []
    assert client.get("/payments").json() == []


# --- изоляция ---

def test_business_data_isolated(client, project_id, make_client):
    contract_id = client.post(f"/projects/{project_id}/contracts", json={"title": "Секрет"}).json()["id"]
    purchase_id = client.post(f"/projects/{project_id}/purchases", json={"item": "Секрет"}).json()["id"]

    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/contracts").json() == []
    assert other.get("/purchases").json() == []
    assert other.get(f"/contracts/{contract_id}").status_code == 404
    assert other.patch(f"/contracts/{contract_id}", json={"status": "signed"}).status_code == 404
    assert other.patch(f"/purchases/{purchase_id}", json={"status": "paid"}).status_code == 404
    assert other.post(f"/projects/{project_id}/contracts", json={"title": "X"}).status_code == 404
    assert other.post(f"/projects/{project_id}/purchases", json={"item": "X"}).status_code == 404
    assert other.get("/dashboard").json() == []
    assert other.get("/team").json()[0]["email"] == "z@x.ru"
