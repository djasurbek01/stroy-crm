import io

from openpyxl import load_workbook

from tests.helpers import register, upload_document
from tests.test_payments import out_doc, statement, upload


def seed(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом на Ленина"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Кирпич", "inn": "6600000001"}).json()["id"]
    client.post(f"/projects/{project}/contracts", json={"title": "Поставка", "amount": 1000.5, "counterparty_id": party})
    client.post(f"/projects/{project}/purchases", json={"item": "Кирпич", "quantity": 100, "unit": "шт", "amount": 500})
    upload_document(client, project, title="Счёт на бетон", doc_type="invoice", number="147", amount="2000", counterparty_id=party)
    upload(client, statement(out_doc("2000", purpose="по счёту № 147")))
    return project


def test_xlsx_export_has_four_sheets_with_data(client):
    seed(client)
    response = client.get("/export.xlsx")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["Договоры", "Счета", "Закупки", "Платежи"]
    contracts = list(workbook["Договоры"].iter_rows(values_only=True))
    assert contracts[0][:3] == ("Объект", "Договор", "Контрагент")
    assert contracts[1][:5] == ("Дом на Ленина", "Поставка", "ООО Кирпич", "6600000001", 1000.5)
    invoices = list(workbook["Счета"].iter_rows(values_only=True))
    assert invoices[1][1] == "147" and invoices[1][5] == 2000 and invoices[1][6] == 2000 and invoices[1][7] == "Оплачен"
    payments = list(workbook["Платежи"].iter_rows(values_only=True))
    assert payments[1][4] == "Расход" and payments[1][8].startswith("№147")


def test_csv_export_is_excel_friendly(client):
    seed(client)
    response = client.get("/export/contracts.csv")
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    text = response.content.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0] == "Объект;Договор;Контрагент;ИНН;Сумма;Статус;Срок"
    assert lines[1].startswith("Дом на Ленина;Поставка;ООО Кирпич;6600000001;1000,5;Черновик")
    assert client.get("/export/bogus.csv").status_code == 404


def test_export_scoped_to_project_and_protected(client, make_client):
    project = seed(client)
    second = client.post("/projects", json={"name": "Склад"}).json()["id"]
    client.post(f"/projects/{second}/contracts", json={"title": "Крыша"})
    text = client.get("/export/contracts.csv", params={"project_id": project}).content.decode("utf-8-sig")
    assert "Поставка" in text and "Крыша" not in text

    other = make_client()
    assert other.get("/export.xlsx").status_code == 401
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/export.xlsx", params={"project_id": project}).status_code == 404
    empty = load_workbook(io.BytesIO(other.get("/export.xlsx").content))
    assert [r for r in empty["Договоры"].iter_rows(min_row=2, values_only=True)] == []


def test_formula_injection_is_neutralised(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    client.post(f"/projects/{project}/contracts", json={"title": "=HYPERLINK(\"http://evil\")"})
    csv_text = client.get("/export/contracts.csv").content.decode("utf-8-sig")
    assert ";\"'=HYPERLINK" in csv_text
    workbook = load_workbook(io.BytesIO(client.get("/export.xlsx").content))
    assert workbook["Договоры"]["B2"].value.startswith("'=")
