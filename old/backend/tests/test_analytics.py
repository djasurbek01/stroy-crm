from datetime import date

import pytest

from tests.helpers import add_colleague, login, register, upload_document
from tests.test_payments import out_doc, statement, upload


@pytest.fixture()
def pipeline(client):
    register(client)
    return client.get("/pipelines").json()[0]


def sid(pipeline, name):
    return next(s["id"] for s in pipeline["stages"] if s["name"] == name)


def deal(client, pipeline, title, amount=100000, **extra):
    return client.post("/deals", json={"pipeline_id": pipeline["id"], "title": title, "amount": amount, **extra}).json()


def move(client, pipeline, deal_id, *names):
    for name in names:
        assert client.post(f"/deals/{deal_id}/move", json={"stage_id": sid(pipeline, name)}).status_code == 200


# --- воронка ---

def test_funnel_counts_conversion_and_totals(client, pipeline):
    a = deal(client, pipeline, "А", 1000000)
    b = deal(client, pipeline, "Б", 500000)
    c = deal(client, pipeline, "В", 300000)
    deal(client, pipeline, "Г", 200000)
    move(client, pipeline, a["id"], "Замер или осмотр", "Смета и КП", "Договор подписан", "Оплачено")
    move(client, pipeline, b["id"], "Замер или осмотр", "Отказ")
    move(client, pipeline, c["id"], "Замер или осмотр")

    data = client.get("/analytics/funnel").json()
    names = [s["name"] for s in data["stages"]]
    assert "Отказ" not in names and names[0] == "Заявка" and names[-1] == "Оплачено"
    assert [s["reached"] for s in data["stages"]] == [4, 3, 1, 1, 1, 1, 1]
    assert [s["conversion_prev"] for s in data["stages"]] == [None, 75, 33, 100, 100, 100, 100]
    by_name = {s["name"]: s for s in data["stages"]}
    assert (by_name["Заявка"]["count"], by_name["Замер или осмотр"]["count"]) == (1, 1)
    assert by_name["Оплачено"]["count"] == 1 and by_name["Оплачено"]["sum"] == 1000000
    assert by_name["Заявка"]["avg_days"] is not None and by_name["Заявка"]["avg_days"] >= 0

    totals = data["totals"]
    assert totals["deals"] == 4 and totals["open"] == 2 and totals["won"] == 1 and totals["lost"] == 1
    assert totals["won_sum"] == 1000000 and totals["open_sum"] == 500000
    assert totals["win_rate"] == 50 and totals["overall_conversion"] == 25
    assert totals["avg_cycle_days"] is not None
    assert data["lost"] == {"count": 1, "sum": 500000}


def test_funnel_skipped_stages_count_as_reached_and_empty_is_safe(client, pipeline):
    empty = client.get("/analytics/funnel").json()
    assert empty["totals"]["deals"] == 0 and empty["totals"]["win_rate"] is None
    assert all(s["conversion_prev"] is None and s["avg_days"] is None for s in empty["stages"])

    jumper = deal(client, pipeline, "Прыжок")
    move(client, pipeline, jumper["id"], "Договор подписан")  # через этапы, без остановок
    stages = {s["name"]: s for s in client.get("/analytics/funnel").json()["stages"]}
    assert stages["Замер или осмотр"]["reached"] == 1 and stages["Смета и КП"]["reached"] == 1


def test_funnel_period_filter_and_unknown_pipeline(client, pipeline):
    deal(client, pipeline, "Свежая")
    assert client.get("/analytics/funnel", params={"days": 7}).json()["totals"]["deals"] == 1
    assert client.get("/analytics/funnel", params={"pipeline_id": 9999}).status_code == 404


# --- цели и план ---

def test_goal_progress_and_permissions(client, pipeline, session_factory, make_client):
    month = date.today().strftime("%Y-%m")
    assert client.get("/analytics/goal").json() == {"month": month, "amount": 0, "won_sum": 0, "won_count": 0, "progress": None}
    won = deal(client, pipeline, "Выигранная", 400000)
    move(client, pipeline, won["id"], "Оплачено")
    other = deal(client, pipeline, "Отказ", 999999)
    move(client, pipeline, other["id"], "Отказ")

    result = client.put("/analytics/goal", json={"month": month, "amount": 1000000}).json()
    assert result["won_sum"] == 400000 and result["won_count"] == 1 and result["progress"] == 40
    assert client.put("/analytics/goal", json={"month": month, "amount": 2000000}).json()["progress"] == 20
    assert client.get("/analytics/goal", params={"month": "2020-01"}).json()["won_sum"] == 0

    assert client.put("/analytics/goal", json={"month": "2026-13", "amount": 1}).status_code == 422
    assert client.put("/analytics/goal", json={"month": month, "amount": -5}).status_code == 422
    assert client.get("/analytics/goal", params={"month": "плохой"}).status_code == 422

    add_colleague(session_factory)
    staff = make_client()
    login(staff, "b@x.ru")
    assert staff.put("/analytics/goal", json={"month": month, "amount": 1}).status_code == 403
    assert staff.get("/analytics/goal").json()["amount"] == 2000000


# --- рабочий стол ---

def test_home_summary(client, pipeline):
    deal(client, pipeline, "Открытая", 700000)
    won = deal(client, pipeline, "Закрытая", 300000)
    move(client, pipeline, won["id"], "Оплачено")
    client.post("/todos", json={"title": "Просроченное дело", "due_date": "2020-01-01"})
    client.post("/todos", json={"title": "Дело на сегодня", "due_date": date.today().isoformat()})
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Кирпич", "inn": "6600000001"}).json()["id"]
    upload_document(client, project, title="Счёт", doc_type="invoice", number="7", amount="50000", counterparty_id=party)
    upload_document(client, project, title="Счёт 2", doc_type="invoice", number="8", amount="30000", counterparty_id=party)
    today_text = date.today().strftime("%d.%m.%Y")
    upload(client, statement(out_doc("50000", purpose="по счёту № 7", when=today_text)))

    home = client.get("/home").json()
    assert home["deals"]["open"] == 1 and home["deals"]["open_sum"] == 700000 and home["deals"]["created_month"] == 2
    assert {s["name"] for s in home["funnel"]} >= {"Заявка", "Оплачено"} and "Отказ" not in {s["name"] for s in home["funnel"]}
    assert home["tasks"]["overdue"] == 1 and home["tasks"]["today"] == 1 and home["tasks"]["total"] == 2
    assert home["tasks"]["items"][0]["title"] == "Просроченное дело"
    assert home["money"]["out_month"] == 50000 and home["money"]["in_month"] == 0
    assert home["money"]["unpaid_count"] == 1 and home["money"]["unpaid_sum"] == 30000
    assert home["goal"]["won_sum"] == 300000
    assert len(home["recent"]) >= 2 and home["recent"][0]["deal"] in ("Открытая", "Закрытая")


# --- поиск ---

def test_search_across_entities_case_insensitive_and_isolated(client, pipeline, make_client):
    deal(client, pipeline, "Дом Иванова", address="Берёзовский")
    party = client.post("/counterparties", json={"name": "ООО Иванов и Ко", "inn": "6600000001"}).json()
    project = client.post("/projects", json={"name": "Склад Иванова"}).json()["id"]
    upload_document(client, project, title="Договор с ИВАНОВЫМ")

    found = client.get("/search", params={"q": "иванов"}).json()
    assert [d["title"] for d in found["deals"]] == ["Дом Иванова"]
    assert [c["name"] for c in found["contacts"]] == ["ООО Иванов и Ко"]
    assert [p["name"] for p in found["projects"]] == ["Склад Иванова"]
    assert [d["title"] for d in found["documents"]] == ["Договор с ИВАНОВЫМ"]
    assert client.get("/search", params={"q": "6600000001"}).json()["contacts"][0]["id"] == party["id"]
    assert client.get("/search", params={"q": "и"}).json() == {"deals": [], "contacts": [], "documents": [], "projects": []}
    assert client.get("/search", params={"q": "берёз"}).json()["deals"]

    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/search", params={"q": "иванов"}).json() == {"deals": [], "contacts": [], "documents": [], "projects": []}
    assert make_client().get("/search", params={"q": "иванов"}).status_code == 401


# --- контакты ---

def test_counterparty_patch_and_overview(client, pipeline):
    party = client.post("/counterparties", json={"name": "Иванов", "kind": "customer"}).json()
    patched = client.patch(f"/counterparties/{party['id']}", json={"phone": "+7 900 111-22-33", "inn": "6600000099"})
    assert patched.status_code == 200 and patched.json()["phone"] == "+7 900 111-22-33" and patched.json()["name"] == "Иванов"

    assert client.patch(f"/counterparties/{party['id']}", json={"kind": "bogus"}).status_code == 422
    assert client.patch(f"/counterparties/{party['id']}", json={"name": ""}).status_code == 422
    assert client.patch(f"/counterparties/{party['id']}", json={"secret": "x"}).status_code == 422
    assert client.patch("/counterparties/9999", json={"name": "X"}).status_code == 404

    d = deal(client, pipeline, "Дом Иванова", 1850000, counterparty_id=party["id"])
    move(client, pipeline, d["id"], "Договор подписан")
    project = client.post("/projects", json={"name": "Склад"}).json()["id"]
    client.post(f"/projects/{project}/contracts", json={"title": "Доп. договор", "amount": 50000, "counterparty_id": party["id"]})
    upload_document(client, project, title="Акт", counterparty_id=party["id"])
    upload(client, statement(out_doc("20000", inn="6600000099", purpose="аванс")))

    overview = client.get(f"/counterparties/{party['id']}/overview").json()
    assert overview["counterparty"]["name"] == "Иванов"
    assert [x["title"] for x in overview["deals"]] == ["Дом Иванова"] and overview["deals"][0]["stage"] == "Договор подписан"
    assert len(overview["contracts"]) == 2 and len(overview["documents"]) == 1 and len(overview["payments"]) == 1
    assert overview["totals"] == {"deals_sum": 1850000, "contracts_sum": 1900000, "paid_out": 20000, "paid_in": 0}


def test_analytics_and_contacts_isolated(client, pipeline, make_client):
    party = client.post("/counterparties", json={"name": "Секрет"}).json()["id"]
    deal(client, pipeline, "Секретная сделка", counterparty_id=party)
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/counterparties/{party}/overview").status_code == 404
    assert other.patch(f"/counterparties/{party}", json={"name": "Взлом"}).status_code == 404
    assert other.get("/analytics/funnel").json()["totals"]["deals"] == 0
    assert other.get("/analytics/funnel", params={"pipeline_id": pipeline["id"]}).status_code == 404
    assert other.get("/home").json()["deals"]["open"] == 0
