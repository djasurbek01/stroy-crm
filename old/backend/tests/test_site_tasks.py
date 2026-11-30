from datetime import date, timedelta

from tests.helpers import add_colleague, login, register


def _project(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]


def _link(client, project):
    return client.post(f"/projects/{project}/customer-link").json()["token"]


def test_staff_creates_task_and_order_and_completes_it(client):
    project = _project(client)
    task = client.post(f"/projects/{project}/site-tasks", json={"title": "Согласовать цвет кровли", "side": "customer"})
    order = client.post(f"/projects/{project}/site-tasks", json={"title": "Укрепить опалубку", "kind": "order", "due_date": "2026-12-01"})
    assert task.status_code == 201 and order.status_code == 201
    assert order.json()["kind"] == "order" and order.json()["side"] == "contractor"
    done = client.patch(f"/site-tasks/{order.json()['id']}", json={"done": True}).json()
    assert done["done"] is True
    titles = [t["title"] for t in client.get(f"/projects/{project}/site-tasks").json()]
    assert titles == ["Согласовать цвет кровли", "Укрепить опалубку"]  # выполненные уходят вниз
    assert client.patch(f"/site-tasks/{order.json()['id']}", json={"done": False}).json()["done"] is False


def test_overdue_flag_and_bad_kind(client):
    project = _project(client)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    item = client.post(f"/projects/{project}/site-tasks", json={"title": "Привезти плитку", "due_date": yesterday}).json()
    assert item["overdue"] is True
    assert client.post(f"/projects/{project}/site-tasks", json={"title": "x", "kind": "bogus"}).status_code == 422
    assert client.post(f"/projects/{project}/site-tasks", json={"title": "   "}).status_code == 422


def test_customer_sees_tasks_adds_a_request_and_closes_only_their_own(client, make_client):
    project = _project(client)
    token = _link(client, project)
    mine = client.post(f"/projects/{project}/site-tasks", json={"title": "Выбрать плитку", "side": "customer"}).json()["id"]
    theirs = client.post(f"/projects/{project}/site-tasks", json={"title": "Залить фундамент", "side": "contractor"}).json()["id"]
    anon = make_client()
    data = anon.get(f"/public/customer/{token}").json()
    assert {t["title"] for t in data["tasks"]} == {"Выбрать плитку", "Залить фундамент"}
    assert anon.post(f"/public/customer/{token}/tasks/{theirs}/done").status_code == 403
    assert anon.post(f"/public/customer/{token}/tasks/{mine}/done").json()["done"] is True
    created = anon.post(f"/public/customer/{token}/tasks", json={"title": "Можно сдвинуть окна?", "author": "Анна"})
    assert created.status_code == 201 and created.json()["source"] == "customer" and created.json()["side"] == "contractor"
    inside = client.get(f"/projects/{project}/site-tasks").json()
    assert any(t["title"] == "Можно сдвинуть окна?" and t["author"] == "Анна" for t in inside)


def test_customer_endpoints_reject_wrong_token_and_other_projects_tasks(client, make_client):
    project = _project(client)
    token = _link(client, project)
    second = client.post("/projects", json={"name": "Баня"}).json()["id"]
    foreign = client.post(f"/projects/{second}/site-tasks", json={"title": "Чужая", "side": "customer"}).json()["id"]
    anon = make_client()
    assert anon.post("/public/customer/nope/tasks", json={"title": "x"}).status_code == 404
    assert anon.post(f"/public/customer/{token}/tasks/{foreign}/done").status_code == 404
    client.delete(f"/projects/{project}/customer-link")
    assert anon.post(f"/public/customer/{token}/tasks", json={"title": "x"}).status_code == 404


def test_customer_payload_has_no_internal_ids(client, make_client):
    project = _project(client)
    token = _link(client, project)
    client.post(f"/projects/{project}/site-tasks", json={"title": "Задача"})
    task = make_client().get(f"/public/customer/{token}").json()["tasks"][0]
    assert set(task) == {"id", "kind", "side", "source", "title", "note", "author", "due_date", "done", "done_at", "overdue"}


def test_other_organization_cannot_touch_tasks(client, make_client):
    project = _project(client)
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Моя"}).json()["id"]
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/projects/{project}/site-tasks").status_code == 404
    assert other.patch(f"/site-tasks/{tid}", json={"done": True}).status_code == 404
    assert other.delete(f"/site-tasks/{tid}").status_code == 404


def test_accountant_reads_but_cannot_write_tasks(client, make_client, session_factory):
    project = _project(client)
    add_colleague(session_factory, role="accountant")
    acc = make_client()
    login(acc, "b@x.ru")
    assert acc.get(f"/projects/{project}/site-tasks").status_code == 200
    assert acc.post(f"/projects/{project}/site-tasks", json={"title": "x"}).status_code == 403
