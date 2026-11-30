from datetime import date, timedelta

import pytest

from app import config, telegram
from app.models import Organization, User
from tests.helpers import add_colleague, login, register


@pytest.fixture()
def pipeline(client):
    register(client)
    return client.get("/pipelines").json()[0]


def stage(pipeline, name):
    return next(s for s in pipeline["stages"] if s["name"] == name)


def new_deal(client, pipeline, **extra):
    body = {"pipeline_id": pipeline["id"], "title": "Дом на Ленина", "amount": 1850000}
    body.update(extra)
    return client.post("/deals", json=body)


def upgrade(session_factory, plan="business"):
    with session_factory() as db:
        db.query(Organization).one().plan = plan
        db.commit()


# --- воронки и этапы ---

def test_default_pipeline_is_created_with_signed_stage_automation(client):
    register(client)
    pipelines = client.get("/pipelines").json()
    assert len(pipelines) == 1 and pipelines[0]["name"] == "Продажи"
    names = [s["name"] for s in pipelines[0]["stages"]]
    assert names == ["Заявка", "Замер или осмотр", "Смета и КП", "Договор подписан", "Объект в работе", "Сдача", "Оплачено", "Отказ"]
    kinds = {s["name"]: s["kind"] for s in pipelines[0]["stages"]}
    assert kinds["Оплачено"] == "won" and kinds["Отказ"] == "lost"
    signed = stage(pipelines[0], "Договор подписан")
    assert [a["action"] for a in signed["automations"]] == ["create_project", "create_tasks", "notify"]
    assert client.get("/pipelines").json()[0]["id"] == pipelines[0]["id"]  # повторно не создаётся


def test_pipeline_limit_by_plan(client, session_factory):
    register(client)
    assert client.post("/pipelines", json={"name": "Закупки"}).status_code == 403
    upgrade(session_factory)
    created = client.post("/pipelines", json={"name": "Ремонт квартир"})
    assert created.status_code == 201
    assert [s["name"] for s in created.json()["stages"]] == ["Новая", "В работе", "Успешно", "Отказ"]
    assert len(client.get("/pipelines").json()) == 2


def test_stage_crud_and_reorder(client, pipeline):
    added = client.post(f"/pipelines/{pipeline['id']}/stages", json={"name": "Согласование с банком"})
    assert added.status_code == 201 and added.json()["position"] == 8
    renamed = client.patch(f"/stages/{added.json()['id']}", json={"name": "Одобрение банка", "kind": "open"})
    assert renamed.json()["name"] == "Одобрение банка"

    ids = [s["id"] for s in client.get("/pipelines").json()[0]["stages"]]
    reordered = client.post(f"/pipelines/{pipeline['id']}/stages/order", json={"ids": list(reversed(ids))}).json()
    assert [s["id"] for s in reordered["stages"]] == list(reversed(ids))
    assert client.post(f"/pipelines/{pipeline['id']}/stages/order", json={"ids": ids[:-1]}).status_code == 422
    assert client.post(f"/pipelines/{pipeline['id']}/stages/order", json={"ids": ids + [9999]}).status_code == 422

    assert client.delete(f"/stages/{added.json()['id']}").status_code == 204


def test_cannot_delete_stage_with_deals_or_last_stage_or_last_pipeline(client, pipeline, session_factory):
    deal = new_deal(client, pipeline).json()
    assert client.delete(f"/stages/{deal['stage_id']}").json()["detail"] == "stage_has_deals"
    assert client.delete(f"/pipelines/{pipeline['id']}").json()["detail"] == "last_pipeline"

    upgrade(session_factory)
    second = client.post("/pipelines", json={"name": "Вторая"}).json()
    new_deal(client, second)
    assert client.delete(f"/pipelines/{second['id']}").json()["detail"] == "pipeline_has_deals"
    third = client.post("/pipelines", json={"name": "Третья"}).json()
    assert client.delete(f"/pipelines/{third['id']}").status_code == 204

    only = client.post("/pipelines", json={"name": "Одноэтапная"}).json()
    for s in only["stages"][:-1]:
        assert client.delete(f"/stages/{s['id']}").status_code == 204
    assert client.delete(f"/stages/{only['stages'][-1]['id']}").json()["detail"] == "last_stage"


def test_automation_validation(client, pipeline):
    sid = stage(pipeline, "Заявка")["id"]
    ok = client.put(
        f"/stages/{sid}/automations",
        json=[{"action": "notify", "params": {"text": "Новая заявка: {deal}"}}],
    )
    assert ok.status_code == 200 and ok.json()[0]["params"] == {"text": "Новая заявка: {deal}"}
    bad = [
        [{"action": "notify", "params": {}}],
        [{"action": "create_tasks", "params": {}}],
        [{"action": "create_tasks", "params": {"tasks": [{"title": " ", "days": 1}]}}],
        [{"action": "create_tasks", "params": {"tasks": [{"title": "X", "assignee": "all", "days": 1}]}}],
        [{"action": "create_tasks", "params": {"tasks": [{"title": "X", "days": -1}]}}],
        [{"action": "launch_rocket", "params": {}}],
    ]
    for payload in bad:
        assert client.put(f"/stages/{sid}/automations", json=payload).status_code == 422, payload
    assert client.put(f"/stages/{sid}/automations", json=[]).json() == []


# --- сделки ---

def test_create_deal_with_new_customer_reuses_it(client, pipeline):
    first = new_deal(client, pipeline, customer_name="Иванов И.", customer_phone="+7 900 000-00-00")
    assert first.status_code == 201
    deal = first.json()
    assert deal["stage_id"] == pipeline["stages"][0]["id"] and deal["state"] == "open"
    assert deal["events"][0]["text"] == "Сделка создана на этапе «Заявка»"
    second = new_deal(client, pipeline, title="Баня", customer_name="Иванов И.").json()
    assert second["counterparty_id"] == deal["counterparty_id"]
    parties = client.get("/counterparties").json()
    assert len(parties) == 1 and parties[0]["kind"] == "customer" and parties[0]["phone"] == "+7 900 000-00-00"


def test_create_deal_validation(client, pipeline, make_client):
    assert new_deal(client, pipeline, amount=-1).status_code == 422
    assert new_deal(client, pipeline, title="").status_code == 422
    assert new_deal(client, pipeline, title="   ").status_code == 422
    assert client.post("/pipelines", json={"name": "  "}).status_code == 422
    assert client.post("/todos", json={"title": "  "}).status_code == 422
    assert client.post("/deals", json={"pipeline_id": 999, "title": "X"}).status_code == 404
    assert new_deal(client, pipeline, stage_id=999).status_code == 404
    assert new_deal(client, pipeline, responsible_id=999).status_code == 404
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    foreign = other.post("/counterparties", json={"name": "Чужой"}).json()["id"]
    assert new_deal(client, pipeline, counterparty_id=foreign).status_code == 404


def test_move_deal_records_history_and_closes_on_won_lost(client, pipeline):
    deal = new_deal(client, pipeline).json()
    moved = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Замер или осмотр")["id"]}).json()
    assert moved["events"][0]["text"] == "Этап: «Заявка» → «Замер или осмотр»" and moved["state"] == "open"

    won = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Оплачено")["id"]}).json()
    assert won["state"] == "won"
    lost = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Отказ")["id"]}).json()
    assert lost["state"] == "lost"
    again = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Заявка")["id"]}).json()
    assert again["state"] == "open"
    count = len(again["events"])
    same = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Заявка")["id"]}).json()
    assert len(same["events"]) == count  # тот же этап: ничего не происходит


def test_cannot_move_to_other_pipeline_or_foreign_stage(client, pipeline, session_factory, make_client):
    upgrade(session_factory)
    other_pipe = client.post("/pipelines", json={"name": "Вторая"}).json()
    deal = new_deal(client, pipeline).json()
    assert client.post(f"/deals/{deal['id']}/move", json={"stage_id": other_pipe["stages"][0]["id"]}).status_code == 404
    assert client.post(f"/deals/{deal['id']}/move", json={"stage_id": 9999}).status_code == 404


def test_notes_patch_and_filters(client, pipeline, session_factory):
    colleague = add_colleague(session_factory)
    a = new_deal(client, pipeline, title="Дом Иванова", address="Берёзовский").json()
    b = new_deal(client, pipeline, title="Баня", responsible_id=colleague).json()
    noted = client.post(f"/deals/{a['id']}/notes", json={"text": "Звонил, просит скидку"})
    assert noted.status_code == 201 and noted.json()["events"][0]["kind"] == "note"
    assert client.post(f"/deals/{a['id']}/notes", json={"text": "   "}).status_code == 422
    assert len(client.get(f"/deals/{a['id']}").json()["events"]) == len(noted.json()["events"])

    patched = client.patch(f"/deals/{a['id']}", json={"amount": 2000000, "due_date": "2026-12-01"}).json()
    assert patched["amount"] == 2000000 and patched["due_date"] == "2026-12-01"

    assert [d["title"] for d in client.get("/deals", params={"q": "берёз"}).json()] == ["Дом Иванова"]
    assert [d["title"] for d in client.get("/deals", params={"responsible_id": colleague}).json()] == ["Баня"]
    assert len(client.get("/deals", params={"pipeline_id": pipeline["id"]}).json()) == 2
    assert b["responsible_id"] == colleague


# --- автоматика «Договор подписан» ---

def test_signed_stage_creates_project_contract_tasks_and_notifies(client, pipeline, session_factory, monkeypatch):
    sent = []
    monkeypatch.setattr(config, "TG_TOKEN", "t")
    monkeypatch.setattr(config, "TG_BOT", "b")
    monkeypatch.setattr(telegram, "sender", lambda chat, text: sent.append((chat, text)) or True)
    colleague = add_colleague(session_factory)
    with session_factory() as db:
        for u in db.query(User).all():
            u.telegram_chat_id = 1000 + u.id
        db.commit()

    deal = new_deal(client, pipeline, customer_name="Иванов", address="Екб, Ленина 10", responsible_id=colleague).json()
    moved = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Договор подписан")["id"]}).json()
    with session_factory() as db:
        telegram.flush_outbox(db)  # то, что в бою делает фоновый процесс

    assert moved["project_id"] is not None
    project = client.get(f"/projects/{moved['project_id']}").json()
    assert project["name"] == "Дом на Ленина" and project["address"] == "Екб, Ленина 10" and project["status"] == "in_progress"
    contracts = client.get("/contracts", params={"project_id": project["id"]}).json()
    assert len(contracts) == 1 and contracts[0]["amount"] == 1850000 and contracts[0]["status"] == "signed"
    assert contracts[0]["counterparty_id"] == moved["counterparty_id"]

    todos = moved["todos"]
    assert sorted(t["title"] for t in todos) == ["Собрать пакет документов по объекту", "Составить список закупок"]
    assert all(t["assignee_id"] == colleague and t["project_id"] == project["id"] for t in todos)
    assert sorted(t["due_date"] for t in todos) == [(date.today() + timedelta(days=d)).isoformat() for d in (2, 3)]

    assert len(sent) == 2 and all(text == "Договор подписан: Дом на Ленина, 1 850 000 ₽" for _, text in sent)
    texts = [e["text"] for e in moved["events"] if e["kind"] == "automation"]
    assert any("Создан объект" in t for t in texts) and any("Поставлено задач: 2" in t for t in texts)


def test_project_is_created_only_once_per_deal(client, pipeline):
    deal = new_deal(client, pipeline).json()
    signed = stage(pipeline, "Договор подписан")["id"]
    client.post(f"/deals/{deal['id']}/move", json={"stage_id": signed})
    client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Смета и КП")["id"]})
    second = client.post(f"/deals/{deal['id']}/move", json={"stage_id": signed}).json()
    assert len(client.get("/projects").json()) == 1
    assert any("второй не создаём" in e["text"] for e in second["events"])


def test_project_limit_blocks_creation_but_not_the_move(client, pipeline):
    for i in range(3):
        client.post("/projects", json={"name": f"Объект {i}"})
    deal = new_deal(client, pipeline).json()
    moved = client.post(f"/deals/{deal['id']}/move", json={"stage_id": stage(pipeline, "Договор подписан")["id"]})
    assert moved.status_code == 200
    body = moved.json()
    assert body["project_id"] is None and body["stage_id"] == stage(pipeline, "Договор подписан")["id"]
    assert any("Объект не создан" in e["text"] for e in body["events"])
    assert len(body["todos"]) == 2  # остальные действия выполнились


def test_broken_automation_does_not_block_the_rest(client, pipeline):
    sid = stage(pipeline, "Заявка")["id"]
    client.put(
        f"/stages/{sid}/automations",
        json=[
            {"action": "create_tasks", "params": {"tasks": [{"title": "Несуществующий", "assignee": 99999, "days": 1}, {"title": "Позвонить клиенту", "assignee": "responsible", "days": 0}]}},
            {"action": "notify", "params": {"text": "Новая заявка {client}"}},
        ],
    )
    deal = new_deal(client, pipeline).json()
    assert [t["title"] for t in deal["todos"]] == ["Позвонить клиенту"]


# --- задачи ---

def test_todos_flow(client, pipeline, session_factory, make_client):
    colleague = add_colleague(session_factory)
    deal = new_deal(client, pipeline).json()
    mine = client.post("/todos", json={"title": "Позвонить заказчику", "deal_id": deal["id"], "due_date": "2020-01-01"}).json()
    other = client.post("/todos", json={"title": "Заказать бетон", "assignee_id": colleague}).json()
    assert mine["overdue"] is True and other["overdue"] is False

    assert [t["title"] for t in client.get("/todos", params={"mine": "true"}).json()] == ["Позвонить заказчику"]
    colleague_client = make_client()
    login(colleague_client, "b@x.ru")
    assert [t["title"] for t in colleague_client.get("/todos", params={"mine": "true"}).json()] == ["Заказать бетон"]

    done = client.patch(f"/todos/{mine['id']}", json={"done": True}).json()
    assert done["done"] is True and done["overdue"] is False
    assert client.get("/todos", params={"mine": "true", "done": "false"}).json() == []
    assert [t["id"] for t in client.get("/todos", params={"deal_id": deal["id"]}).json()] == [mine["id"]]
    assert client.post("/todos", json={"title": "X", "assignee_id": 9999}).status_code == 404
    assert client.post("/todos", json={"title": "X", "deal_id": 9999}).status_code == 404


# --- демо и изоляция ---

def test_demo_has_deals_and_they_are_removed_with_it(client):
    register(client)
    project = client.post("/demo").json()
    deals = client.get("/deals").json()
    assert len(deals) == 4 and all(d["is_demo"] for d in deals)
    linked = next(d for d in deals if d["title"] == "Жилой дом на Ленина")
    assert linked["project_id"] == project["id"]
    assert client.delete("/demo").status_code == 204
    assert client.get("/deals").json() == []


def test_crm_data_isolated_between_orgs(client, pipeline, make_client):
    deal = new_deal(client, pipeline).json()
    todo = client.post("/todos", json={"title": "Секрет", "deal_id": deal["id"]}).json()

    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/deals").json() == []
    assert other.get("/todos").json() == []
    own = other.get("/pipelines").json()[0]
    assert own["id"] != pipeline["id"]
    assert other.get(f"/deals/{deal['id']}").status_code == 404
    assert other.patch(f"/deals/{deal['id']}", json={"title": "Взлом"}).status_code == 404
    assert other.post(f"/deals/{deal['id']}/move", json={"stage_id": own["stages"][1]["id"]}).status_code == 404
    assert other.post(f"/deals/{deal['id']}/notes", json={"text": "x"}).status_code == 404
    assert other.patch(f"/todos/{todo['id']}", json={"done": True}).status_code == 404
    assert other.post("/deals", json={"pipeline_id": pipeline["id"], "title": "X"}).status_code == 404
    assert other.patch(f"/stages/{pipeline['stages'][0]['id']}", json={"name": "Взлом"}).status_code == 404
    assert other.put(f"/stages/{pipeline['stages'][0]['id']}/automations", json=[]).status_code == 404
    assert other.delete(f"/pipelines/{pipeline['id']}").status_code == 404
    assert other.post(f"/pipelines/{pipeline['id']}/stages", json={"name": "X"}).status_code == 404


def test_demo_removal_also_cleans_projects_made_by_demo_deals(client):
    """Автоматика на демо-сделке создаёт ещё один демо-проект: удалиться должно всё, без сирот."""
    register(client)
    client.post("/demo")
    pipeline = client.get("/pipelines").json()[0]
    quote = next(d for d in client.get("/deals").json() if d["title"] == "Коттедж Сидоровых")
    signed = stage(pipeline, "Договор подписан")["id"]
    moved = client.post(f"/deals/{quote['id']}/move", json={"stage_id": signed}).json()
    assert moved["project_id"] is not None and len(client.get("/projects").json()) == 2
    assert client.get("/todos", params={"mine": "true"}).json() != []

    assert client.delete("/demo").status_code == 204
    assert client.get("/projects").json() == []
    assert client.get("/deals").json() == []
    assert client.get("/todos").json() == []
    assert client.get("/contracts").json() == []
    assert client.get("/payments").json() == []
    assert client.get("/documents").json() == []
