from tests.helpers import add_colleague, login, register, upload_document


def _project(client, name="Дом"):
    return client.post("/projects", json={"name": name}).json()["id"]


def test_receipt_keeps_category_and_amount(client):
    register(client)
    project = _project(client)
    created = upload_document(client, project, title="Чек Леруа", doc_type="receipt", category="materials", amount="1250.50")
    assert created.status_code == 201
    body = created.json()
    assert body["doc_type"] == "receipt" and body["category"] == "materials" and body["amount"] == 1250.5


def test_unknown_category_is_rejected(client):
    register(client)
    project = _project(client)
    response = upload_document(client, project, title="Чек", doc_type="receipt", category="пиво")
    assert response.status_code == 422 and response.json()["detail"] == "bad_category"


def test_category_is_ignored_for_other_document_types(client):
    register(client)
    project = _project(client)
    doc = upload_document(client, project, title="Договор", doc_type="contract", category="fuel").json()
    assert doc["category"] == ""


def test_summary_splits_spending_by_object_and_category(client):
    register(client)
    house = _project(client, "Дом на Лесной")
    bath = _project(client, "Баня")
    upload_document(client, house, title="Чек 1", doc_type="receipt", category="materials", amount="1000")
    upload_document(client, house, title="Чек 2", doc_type="receipt", category="fuel", amount="500")
    upload_document(client, bath, title="Чек 3", doc_type="receipt", category="materials", amount="300")
    summary = client.get("/expenses/summary").json()
    assert summary["total"] == 1800
    by_name = {p["name"]: p for p in summary["projects"]}
    assert by_name["Дом на Лесной"]["total"] == 1500
    assert by_name["Дом на Лесной"]["by_category"] == {"materials": 1000, "fuel": 500}
    assert by_name["Баня"]["total"] == 300
    assert summary["projects"][0]["name"] == "Дом на Лесной"  # сначала где потрачено больше
    assert summary["unresolved"] == 0


def test_receipts_without_amount_or_category_are_flagged_not_hidden(client):
    register(client)
    project = _project(client)
    upload_document(client, project, title="Фото без суммы", doc_type="receipt")
    upload_document(client, project, title="Без статьи", doc_type="receipt", amount="700")
    summary = client.get("/expenses/summary").json()
    row = summary["projects"][0]
    assert row["count"] == 2 and row["no_amount"] == 1 and row["no_category"] == 1
    assert row["total"] == 700 and summary["unresolved"] == 2


def test_rejected_and_deleted_receipts_do_not_count(client):
    register(client)
    project = _project(client)
    doc = upload_document(client, project, title="Лишний", doc_type="receipt", category="tools", amount="900").json()
    client.delete(f"/documents/{doc['id']}")
    assert client.get("/expenses/summary").json()["total"] == 0


def test_only_money_roles_see_the_summary(client, session_factory):
    register(client)
    add_colleague(session_factory, role="foreman")
    client.post("/auth/logout")
    login(client, "b@x.ru")
    assert client.get("/expenses/summary").status_code == 403


def test_other_organization_receipts_are_invisible(client):
    register(client)
    project = _project(client)
    upload_document(client, project, title="Чек", doc_type="receipt", category="materials", amount="100")
    client.post("/auth/logout")
    register(client, email="z@x.ru", org_name="Чужая")
    assert client.get("/expenses/summary").json() == {"projects": [], "total": 0, "unresolved": 0}
