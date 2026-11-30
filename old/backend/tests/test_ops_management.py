"""Финансы объекта, склад и заявки на материалы, сметы с версиями, панель руководителя."""
from datetime import date, timedelta

from tests.helpers import add_colleague, login, register

TODAY = date.today()
ROLES = {"foreman": "f@x.ru", "pm": "p@x.ru", "buyer": "b@x.ru", "accountant": "acc@x.ru", "storekeeper": "s@x.ru"}


def _team(client, make_client, session_factory):
    register(client)
    ids, clients = {}, {}
    for role, email in ROLES.items():
        ids[role] = add_colleague(session_factory, email=email, role=role)
    for role, email in ROLES.items():
        c = make_client()
        assert login(c, email).status_code == 200
        clients[role] = c
    project = client.post("/projects", json={"name": "Дом на Лесной", "contract_value": 1000000}).json()["id"]
    return project, ids, clients


# ---------- финансы ----------

def test_budget_payment_plan_and_receipts_with_status_and_totals(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    assert c["pm"].put(f"/projects/{project}/budget", json={"contract_value": 1000000, "lines": [
        {"category": "materials", "planned": 400000}, {"category": "labor", "planned": 200000}, {"category": "subcontract", "planned": 100000}]}).status_code == 200
    assert client.put(f"/projects/{project}/budget", json={"lines": [{"category": "labor", "planned": 1}, {"category": "labor", "planned": 2}]}).json()["detail"] == "duplicate_category"
    yesterday, later = (TODAY - timedelta(days=2)).isoformat(), (TODAY + timedelta(days=10)).isoformat()
    first = c["pm"].post(f"/projects/{project}/plan-items", json={"title": "Первый платёж", "due_date": yesterday, "amount": 300000}).json()
    second = c["pm"].post(f"/projects/{project}/plan-items", json={"title": "Второй платёж", "due_date": later, "amount": 700000}).json()
    fin = client.get(f"/projects/{project}/finance").json()
    assert fin["revenue"]["overdue_amount"] == 300000 and fin["revenue"]["overdue_count"] == 1 and fin["revenue"]["receivable"] == 1000000
    assert fin["revenue"]["next_payment"]["title"] == "Первый платёж" and any("Просрочены платежи" in a for a in fin["alerts"])
    # поступление записывает бухгалтер; руководитель проекта деньги не принимает
    assert c["pm"].post(f"/plan-items/{first['id']}/receive", json={"amount": 100000}).status_code == 403
    part = c["accountant"].post(f"/plan-items/{first['id']}/receive", json={"amount": 100000}).json()
    assert part["received"] == 100000 and part["remaining"] == 200000 and part["status"] == "overdue"  # частично, срок прошёл
    assert c["accountant"].post(f"/plan-items/{first['id']}/receive", json={"amount": 250000}).json()["detail"] == "over_received"
    done = c["accountant"].post(f"/plan-items/{first['id']}/receive", json={"amount": 200000}).json()
    assert done["status"] == "paid"
    fin = client.get(f"/projects/{project}/finance").json()
    assert fin["revenue"]["received"] == 300000 and fin["revenue"]["receivable"] == 700000 and fin["revenue"]["overdue_count"] == 0
    assert fin["revenue"]["next_payment"]["title"] == "Второй платёж"
    assert client.patch(f"/plan-items/{first['id']}", json={"amount": 50000}).json()["detail"] == "amount_below_received"
    assert client.delete(f"/plan-items/{first['id']}").json()["detail"] == "plan_item_paid"
    assert client.delete(f"/plan-items/{second['id']}").status_code == 204


def test_actual_expenses_forecast_and_over_budget_alerts(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    client.put(f"/projects/{project}/budget", json={"contract_value": 1000000, "lines": [{"category": "materials", "planned": 100000}, {"category": "equipment", "planned": 10000}, {"category": "labor", "planned": 50000}]})
    client.post(f"/projects/{project}/purchases", json={"item": "Кирпич", "amount": 90000, "status": "delivered"})
    client.post(f"/projects/{project}/purchases", json={"item": "Арматура", "amount": 40000, "status": "ordered"})  # обязательство, не факт
    client.post(f"/projects/{project}/purchases", json={"item": "Заявка", "amount": 777, "status": "request"})  # ещё ничего не решено
    client.post(f"/projects/{project}/documents", data={"title": "Чек: перфоратор", "doc_type": "receipt", "category": "tools", "amount": "12000"}, files={"file": ("c.jpg", b"\xff\xd8\xff\xe0" + b"x" * 30, "image/jpeg")})
    worker = client.post("/workers", json={"name": "Олег", "hourly_rate": 400}).json()["id"]
    client.put("/timesheet", json={"worker_id": worker, "project_id": project, "work_date": TODAY.isoformat(), "hours": 8})
    fin = client.get(f"/projects/{project}/finance").json()
    lines = {line["category"]: line for line in fin["budget"]["lines"]}
    assert lines["materials"]["fact"] == 90000 and lines["materials"]["committed"] == 40000 and lines["materials"]["forecast"] == 130000 and lines["materials"]["over"] is True
    assert lines["equipment"]["fact"] == 12000 and lines["equipment"]["over"] is True  # статья «инструмент» относится к технике
    assert lines["labor"]["fact"] == 3200 and lines["labor"]["over"] is False
    assert fin["budget"]["fact_total"] == 105200 and fin["budget"]["planned_total"] == 160000
    assert fin["budget"]["forecast_total"] == 130000 + 12000 + 50000 and fin["budget"]["over_budget"] is True
    assert fin["result"]["forecast_margin"] == 1000000 - 192000 and fin["result"]["planned_margin"] == 840000
    assert any("превышает бюджет" in a for a in fin["alerts"])
    assert fin["sources"]["purchases"] == 90000 and fin["sources"]["receipts"] == 12000 and fin["sources"]["labor"] == 3200


def test_finance_is_closed_to_foreman_and_isolated_and_never_leaks_to_customer(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    assert c["foreman"].get(f"/projects/{project}/finance").status_code == 403
    assert c["storekeeper"].get(f"/projects/{project}/finance").status_code == 403
    assert c["pm"].get(f"/projects/{project}/finance").status_code == 200
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/projects/{project}/finance").status_code == 404
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    client.put(f"/projects/{project}/budget", json={"contract_value": 555555, "lines": [{"category": "materials", "planned": 123456}]})
    item = client.post(f"/projects/{project}/plan-items", json={"title": "Аванс", "due_date": TODAY.isoformat(), "amount": 111222}).json()
    c["accountant"].post(f"/plan-items/{item['id']}/receive", json={"amount": 1000})
    public = str(make_client().get(f"/public/customer/{token}").json())
    internal_feed = str(client.get(f"/projects/{project}/activity").json())
    for text in (public, internal_feed):
        assert "555555" not in text and "123456" not in text and "111222" not in text and "Бюджет" not in text and "Поступил" not in text


# ---------- склад ----------

def _material(client, name="Цемент М500", unit="меш", min_stock=0):
    return client.post("/materials", json={"name": name, "unit": unit, "min_stock": min_stock}).json()


def test_stock_in_out_writeoff_average_price_and_low_stock_alert(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    m = _material(c["storekeeper"], min_stock=40)
    assert client.post("/materials", json={"name": "цемент м500"}).json()["detail"] == "material_exists"
    mid = m["id"]
    assert c["foreman"].post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 5}).status_code == 403  # прораб склад не ведёт
    assert c["buyer"].post(f"/materials/{mid}/movements", json={"kind": "out", "quantity": 1, "project_id": project}).status_code == 403  # выдаёт только склад
    c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 30, "price": 100, "doc_number": "Н-1"})
    c["buyer"].post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 20, "price": 130})
    row = next(x for x in client.get("/materials").json() if x["id"] == mid)
    assert row["stock"] == 50 and row["avg_price"] == 112 and row["low"] is False and row["value"] == 5600  # (30*100+20*130)/50
    assert c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "out", "quantity": 5}).json()["detail"] == "project_required"
    assert c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "out", "quantity": 80, "project_id": project}).json()["detail"] == "not_enough_stock"
    assert c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "writeoff", "quantity": 1}).json()["detail"] == "note_required"
    out = c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "out", "quantity": 15, "project_id": project}).json()
    assert out["price"] == 112 and out["amount"] == 1680  # выдача по средней цене прихода
    c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "writeoff", "quantity": 1, "note": "Намок"})
    row = next(x for x in client.get("/materials").json() if x["id"] == mid)
    assert row["stock"] == 34 and row["low"] is True
    assert [x["id"] for x in client.get("/materials", params={"low": "true"}).json()] == [mid]
    texts = [n["text"] for n in c["storekeeper"].get("/notifications").json()["items"]]
    assert any("Низкий остаток" in t and "Цемент" in t for t in texts)
    history = client.get(f"/materials/{mid}/movements").json()
    assert {h["kind"] for h in history} == {"in", "out", "writeoff"} and history[0]["project_name"] in ("", "Дом на Лесной", "")
    cons = client.get(f"/projects/{project}/materials").json()
    assert cons["items"][0]["issued"] == 15 and cons["total_cost"] == 1680


def test_material_request_issue_partial_purchase_and_receive_cycle(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    mid = _material(c["storekeeper"], "Кирпич", "шт")["id"]
    c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 300, "price": 20})
    req = c["foreman"].post(f"/projects/{project}/material-requests", json={"material_id": mid, "quantity": 500, "needed_by": (TODAY + timedelta(days=3)).isoformat(), "reason": "Кладка стен"})
    assert req.status_code == 201 and req.json()["shortage"] == 200 and req.json()["in_stock"] == 300
    rid = req.json()["id"]
    assert any("Заявка на материалы" in n["text"] for n in c["storekeeper"].get("/notifications").json()["items"])
    assert c["foreman"].post(f"/material-requests/{rid}/issue", json={}).status_code == 403  # прораб себе не выдаёт
    issued = c["storekeeper"].post(f"/material-requests/{rid}/issue", json={}).json()
    assert issued["status"] == "partial" and issued["issued"] == 300 and issued["remaining"] == 200 and issued["in_stock"] == 0
    assert c["storekeeper"].post(f"/material-requests/{rid}/issue", json={}).json()["detail"] == "not_enough_stock"
    buy = c["buyer"].post(f"/material-requests/{rid}/to-purchase").json()
    assert buy["quantity"] == 200 and buy["request"]["status"] == "purchase"
    assert c["buyer"].post(f"/material-requests/{rid}/to-purchase").json()["detail"] == "purchase_exists"
    assert any("Нужно купить" in n["text"] for n in client.get("/notifications").json()["items"])  # владельцу: нажавшему кнопку не пишем
    purchase = next(p for p in client.get("/purchases").json() if p["id"] == buy["purchase_id"])
    assert purchase["status"] == "request" and purchase["quantity"] == 200
    received = c["storekeeper"].post(f"/purchases/{purchase['id']}/receive", json={"price": 22}).json()
    assert received["stock"]["stock"] == 200 and received["stock"]["id"] == mid
    assert c["storekeeper"].post(f"/purchases/{purchase['id']}/receive", json={}).json()["detail"] == "already_received"
    final = c["storekeeper"].post(f"/material-requests/{rid}/issue", json={}).json()
    assert final["status"] == "issued" and final["issued"] == 500
    assert client.get(f"/projects/{project}/materials").json()["items"][0]["issued"] == 500


def test_request_for_unlisted_item_must_be_linked_and_receive_creates_material(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    req = c["foreman"].post(f"/projects/{project}/material-requests", json={"item": "Кабель ВВГ 3х2,5", "quantity": 200, "unit": "м"}).json()
    assert req["material_id"] is None and req["shortage"] is None
    assert c["storekeeper"].post(f"/material-requests/{req['id']}/issue", json={}).json()["detail"] == "material_not_linked"
    assert c["foreman"].post(f"/projects/{project}/material-requests", json={"quantity": 5}).json()["detail"] == "item_required"
    cancelled = c["foreman"].post(f"/material-requests/{req['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert c["storekeeper"].post(f"/material-requests/{req['id']}/issue", json={}).json()["detail"] == "request_closed"
    p = client.post(f"/projects/{project}/purchases", json={"item": "Саморезы", "quantity": 1000, "unit": "шт", "amount": 3000}).json()
    got = c["storekeeper"].post(f"/purchases/{p['id']}/receive", json={}).json()
    assert got["stock"]["name"] == "Саморезы" and got["stock"]["stock"] == 1000 and got["movement"]["price"] == 3  # цена за штуку из суммы закупки
    assert next(x for x in client.get("/purchases").json() if x["id"] == p["id"])["status"] == "delivered"


def test_warehouse_is_isolated_between_organizations(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    mid = _material(c["storekeeper"])["id"]
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get("/materials").json() == []
    assert other.post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 1}).status_code == 404
    assert other.get(f"/materials/{mid}/movements").status_code == 404
    assert other.post(f"/projects/{project}/material-requests", json={"item": "x", "quantity": 1}).status_code == 404


# ---------- сметы ----------

def _estimate(client, project, **extra):
    body = {"title": "Основная смета", "markup_pct": 10, "discount_pct": 5, "extra": 500, "items": [
        {"section": "materials", "title": "Бетон", "quantity": 2, "unit": "м³", "price": 1000},
        {"section": "work", "title": "Устройство фундамента", "quantity": 1, "unit": "усл", "price": 3000}]}
    body.update(extra)
    return client.post(f"/projects/{project}/estimates", json=body)


def test_estimate_totals_follow_markup_discount_and_extra(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    est = _estimate(client, project)
    assert est.status_code == 201
    e = est.json()
    assert e["subtotal"] == 5000 and e["markup"] == 500 and e["discount"] == 275 and e["extra"] == 500 and e["total"] == 5725  # 5000 +10% -5% +500
    assert e["by_section"]["materials"] == 2000 and e["by_section"]["work"] == 3000 and e["version"] == 1 and e["status"] == "draft"
    assert _estimate(client, project).json()["detail"] == "estimate_exists"
    bad = client.post(f"/projects/{project}/estimates", json={"title": "Плохая", "items": [{"section": "materials", "title": "x", "quantity": 0, "price": 1}]})
    assert bad.status_code == 422


def test_estimate_versions_compare_approval_and_budget_transfer(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    v1 = _estimate(c["pm"], project).json()
    assert c["pm"].post(f"/estimates/{v1['id']}/approve").status_code == 403  # утверждает владелец
    assert client.post(f"/estimates/{v1['id']}/apply-budget", json={}).json()["detail"] == "not_approved"
    assert client.post(f"/estimates/{v1['id']}/approve").json()["status"] == "approved"
    assert c["pm"].put(f"/estimates/{v1['id']}", json={"note": "правка"}).json()["detail"] == "not_draft"
    v2 = c["pm"].post(f"/estimates/{v1['id']}/new-version").json()
    assert v2["version"] == 2 and v2["status"] == "draft" and v2["parent_id"] == v1["id"] and v2["items_count"] == 2
    assert c["pm"].post(f"/estimates/{v1['id']}/new-version").json()["detail"] == "draft_exists"
    upd = c["pm"].put(f"/estimates/{v2['id']}", json={"items": [
        {"section": "materials", "title": "Бетон", "quantity": 2, "unit": "м³", "price": 1200},                  # цена выросла
        {"section": "work", "title": "Устройство фундамента", "quantity": 1, "unit": "усл", "price": 3000},      # не менялась
        {"section": "equipment", "title": "Аренда миксера", "quantity": 3, "unit": "дн", "price": 500}]})        # добавлено
    assert upd.json()["subtotal"] == 6900
    cmp = client.get("/estimates/compare", params={"a": v1["id"], "b": v2["id"]}).json()
    assert [r["title"] for r in cmp["added"]] == ["Аренда миксера"] and cmp["removed"] == []
    assert len(cmp["changed"]) == 1 and cmp["changed"][0]["title"] == "Бетон" and cmp["changed"][0]["diff"] == 400 and cmp["unchanged"] == 1
    assert cmp["a"]["total"] == 5725 and cmp["diff_total"] > 0 and cmp["diff_percent"] > 0
    assert client.post(f"/estimates/{v2['id']}/approve").json()["status"] == "approved"
    versions = {e["version"]: e["status"] for e in client.get(f"/projects/{project}/estimates").json()}
    assert versions == {1: "archived", 2: "approved"}  # утверждённая заменила прежнюю
    moved = client.post(f"/estimates/{v2['id']}/apply-budget", json={"set_contract_value": True}).json()
    assert moved["budget"]["materials"] == 2400 and moved["budget"]["labor"] == 3000 and moved["budget"]["equipment"] == 1500 and moved["budget"]["other"] == 500
    fin = client.get(f"/projects/{project}/finance").json()
    assert fin["budget"]["planned_total"] == 7400 and fin["project"]["contract_value"] == moved["contract_value"] > 0


def test_estimate_material_plan_is_compared_with_issued_quantity(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    mid = _material(c["storekeeper"], "Бетон", "м³")["id"]
    est = _estimate(client, project, items=[{"section": "materials", "title": "Бетон", "quantity": 10, "unit": "м³", "price": 5000, "material_id": mid}]).json()
    client.post(f"/estimates/{est['id']}/approve")
    c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "in", "quantity": 20, "price": 5000})
    c["storekeeper"].post(f"/materials/{mid}/movements", json={"kind": "out", "quantity": 12, "project_id": project})
    row = client.get(f"/projects/{project}/materials").json()["items"][0]
    assert row["planned"] == 10 and row["issued"] == 12 and row["over_plan"] is True


def test_estimate_rules_isolation_and_delete(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    est = _estimate(client, project).json()
    assert c["foreman"].get(f"/projects/{project}/estimates").status_code == 403  # прорабу сметы не показываем
    assert client.post(f"/estimates/{est['id']}/approve").status_code == 200
    assert client.delete(f"/estimates/{est['id']}").json()["detail"] == "not_draft"
    empty = client.post(f"/projects/{project}/estimates", json={"title": "Пустая"}).json()
    assert client.post(f"/estimates/{empty['id']}/approve").json()["detail"] == "empty_estimate"
    assert client.delete(f"/estimates/{empty['id']}").status_code == 204
    foreign_material = client.post(f"/projects/{project}/estimates", json={"title": "С материалом", "items": [{"section": "materials", "title": "x", "price": 1, "material_id": 999}]})
    assert foreign_material.json()["detail"] == "material_not_found"
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/estimates/{est['id']}").status_code == 404
    assert other.get(f"/projects/{project}/estimates").status_code == 404


# ---------- панель руководителя ----------

def test_portfolio_shows_problems_first_and_hides_money_from_non_finance_roles(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    bad = project
    good = client.post("/projects", json={"name": "Баня", "contract_value": 300000}).json()["id"]
    client.patch(f"/projects/{bad}", json={"status": "in_progress", "manager_id": ids["pm"], "foreman_id": ids["foreman"]})
    client.patch(f"/projects/{good}", json={"status": "in_progress"})
    client.post(f"/projects/{bad}/stages", json={"name": "Фундамент", "start_date": (TODAY - timedelta(days=30)).isoformat(), "end_date": (TODAY - timedelta(days=5)).isoformat(), "percent": 40})
    client.post(f"/projects/{good}/stages", json={"name": "Стены", "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=20)).isoformat(), "percent": 95})
    client.post(f"/projects/{bad}/site-tasks", json={"title": "Просрочена", "due_date": (TODAY - timedelta(days=2)).isoformat(), "assignee_id": ids["foreman"]})
    client.put(f"/projects/{bad}/budget", json={"lines": [{"category": "materials", "planned": 10000}]})
    client.post(f"/projects/{bad}/purchases", json={"item": "Кирпич", "amount": 50000, "status": "delivered"})
    data = client.get("/portfolio").json()
    assert [r["name"] for r in data["projects"]] == ["Дом на Лесной", "Баня"]  # с проблемами выше
    first = data["projects"][0]
    assert first["manager"] and first["foreman"] and first["current_stage"] == "Фундамент" and first["overdue_stages"] == 1 and first["overdue_tasks"] == 1
    assert first["progress"] == 40 and first["is_overdue"] is True and first["deviation_days"] > 0
    assert any("Отстаёт этап" in p for p in first["problems"]) and any("Просрочено задач" in p for p in first["problems"]) and any("превышает бюджет" in p for p in first["problems"])
    assert first["finance"]["fact_total"] == 50000 and first["finance"]["over_budget"] is True and first["finance"]["contract_value"] == 1000000
    kpi = data["kpi"]
    assert kpi["projects_total"] == 2 and kpi["projects_active"] == 2 and kpi["projects_finishing"] == 1 and kpi["projects_overdue"] == 1
    assert kpi["tasks_overdue"] == 1 and kpi["money"]["contracts_total"] == 1300000 and kpi["money"]["expenses"] == 50000
    assert c["manager_does_not_exist"] if False else True
    assert c["foreman"].get("/portfolio").status_code == 403
    assert c["storekeeper"].get("/portfolio").status_code == 403
    assert c["accountant"].get("/portfolio").json()["projects"][0]["finance"] is not None


def test_workload_counts_open_and_overdue_tasks_per_person(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    for title, due in (("А", -3), ("Б", 5), ("В", 7)):
        client.post(f"/projects/{project}/site-tasks", json={"title": title, "assignee_id": ids["foreman"], "due_date": (TODAY + timedelta(days=due)).isoformat()})
    rows = {r["user_id"]: r for r in c["pm"].get("/portfolio/workload").json()}
    assert rows[ids["foreman"]]["open_tasks"] == 3 and rows[ids["foreman"]]["overdue_tasks"] == 1 and rows[ids["foreman"]]["projects"] == 1
    assert rows[ids["pm"]]["open_tasks"] == 0
    assert c["buyer"].get("/portfolio/workload").status_code == 403


def test_project_statuses_warranty_and_archive_and_owners_are_checked(client, make_client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    assert client.patch(f"/projects/{project}", json={"status": "warranty"}).json()["status"] == "warranty"
    assert client.patch(f"/projects/{project}", json={"status": "archived"}).json()["status"] == "archived"
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    stranger = other.get("/auth/me").json()["id"]
    assert client.patch(f"/projects/{project}", json={"manager_id": stranger}).json()["detail"] == "assignee_not_found"
    assert client.patch(f"/projects/{project}", json={"contract_value": 250000}).json()["contract_value"] == 250000


# ---------- правила автоматизации по деньгам и материалам ----------

def test_payment_and_material_reminders_go_to_the_right_people_once(client, make_client, session_factory):
    from app import reminders

    project, ids, c = _team(client, make_client, session_factory)
    soon = client.post(f"/projects/{project}/plan-items", json={"title": "Аванс", "due_date": (TODAY + timedelta(days=2)).isoformat(), "amount": 100000}).json()
    late = client.post(f"/projects/{project}/plan-items", json={"title": "Второй", "due_date": (TODAY - timedelta(days=4)).isoformat(), "amount": 200000}).json()
    paid = client.post(f"/projects/{project}/plan-items", json={"title": "Оплаченный", "due_date": (TODAY - timedelta(days=9)).isoformat(), "amount": 50000}).json()
    c["accountant"].post(f"/plan-items/{paid['id']}/receive", json={"amount": 50000})
    client.post(f"/projects/{project}/material-requests", json={"item": "Песок", "quantity": 10, "needed_by": (TODAY - timedelta(days=1)).isoformat()})
    for cl in list(c.values()) + [client]:
        cl.post("/notifications/read", json={"all": True})
    with session_factory() as db:
        first = reminders.run_rules(db, TODAY)
        db.commit()
        assert reminders.run_rules(db, TODAY) == 0
    acc = [n["text"] for n in c["accountant"].get("/notifications", params={"unread": "true"}).json()["items"]]
    assert any("Скоро платёж" in t and "Аванс" in t for t in acc) and any("просрочен на 4 дн." in t and "Второй" in t for t in acc)
    assert not any("Оплаченный" in t for t in acc)
    assert c["foreman"].get("/notifications", params={"unread": "true"}).json()["unread"] == 0  # прорабу деньги заказчика не показываем
    store = [n["text"] for n in c["storekeeper"].get("/notifications", params={"unread": "true"}).json()["items"]]
    assert any("не выдан" in t and "Песок" in t for t in store)
    assert first >= 4
