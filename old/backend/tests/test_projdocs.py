import json

from tests.helpers import add_colleague, login, register

PDF = b"%PDF-1.4 test"


def _setup(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]


def _doc(client, project, chain, title="Раздел КР", content=PDF, **extra):
    return client.post(
        f"/projects/{project}/proj-docs",
        data={"title": title, "chain": json.dumps(chain), **extra},
        files={"file": ("kr.pdf", content, "application/pdf")},
    )


def test_chain_runs_in_order_and_release_needs_all_visas(client):
    project = _setup(client)
    doc = _doc(client, project, [{"label": "Главный инженер"}, {"label": "Заказчик", "side": "customer"}]).json()
    assert doc["status"] == "on_review" and doc["version"] == 1
    first, second = doc["visas"]
    assert doc["active_visa_id"] == first["id"]
    assert client.post(f"/proj-docs/{doc['id']}/release").json()["detail"] == "not_approved"
    done = client.post(f"/proj-docs/{doc['id']}/visas/{first['id']}/decide", json={"decision": "approved", "comment": "ок"}).json()
    assert done["visas"][0]["decision"] == "approved" and done["active_visa_id"] == second["id"] and done["status"] == "on_review"


def test_customer_signs_his_visa_by_link_and_then_work_is_released(client, make_client):
    project = _setup(client)
    doc = _doc(client, project, [{"label": "Прораб"}, {"label": "Заказчик", "side": "customer"}]).json()
    staff_visa, cust_visa = doc["visas"]
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    anon = make_client()
    path = f"/public/customer/{token}/docs/{doc['id']}/visas/{cust_visa['id']}/decide"
    assert anon.post(path, json={"decision": "approved"}).json()["detail"] == "visa_not_active"  # очередь ещё у прораба
    client.post(f"/proj-docs/{doc['id']}/visas/{staff_visa['id']}/decide", json={"decision": "approved"})
    signed = anon.post(path, json={"decision": "approved", "name": "Анна", "comment": "Согласовано"}).json()
    assert signed["status"] == "approved" and signed["visas"][1]["decided_by"] == "Анна"
    assert anon.post(f"/public/customer/{token}/docs/{doc['id']}/visas/{staff_visa['id']}/decide", json={"decision": "rejected"}).status_code == 403
    released = client.post(f"/proj-docs/{doc['id']}/release").json()
    assert released["status"] == "in_work" and released["released_by"] == "Иван"


def test_rejection_stops_the_chain_and_new_version_restarts_it(client):
    project = _setup(client)
    doc = _doc(client, project, [{"label": "Инженер"}, {"label": "Директор"}]).json()
    out = client.post(f"/proj-docs/{doc['id']}/visas/{doc['visas'][0]['id']}/decide", json={"decision": "rejected", "comment": "Нет узла"}).json()
    assert out["status"] == "rejected" and out["active_visa_id"] is None
    assert client.post(f"/proj-docs/{doc['id']}/visas/{doc['visas'][1]['id']}/decide", json={"decision": "approved"}).json()["detail"] == "visa_not_active"
    v2 = client.post(f"/proj-docs/{doc['id']}/version", files={"file": ("kr2.pdf", b"%PDF-1.4 v2", "application/pdf")}).json()
    assert v2["version"] == 2 and v2["status"] == "on_review" and [v["decision"] for v in v2["visas"]] == ["pending", "pending"]
    assert client.get(v2["url"]).content == b"%PDF-1.4 v2"


def test_chain_validation_and_foreign_user(client, make_client):
    project = _setup(client)
    assert _doc(client, project, []).json()["detail"] == "chain_required"
    assert _doc(client, project, [{"label": "  "}]).json()["detail"] == "chain_invalid"
    assert _doc(client, project, [{"label": "x"}] * 11).json()["detail"] == "chain_too_long"
    assert _doc(client, project, [{"label": "Инженер"}], title="   ").status_code in (422,)
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    foreign_id = other.get("/auth/me").json()
    uid = foreign_id.get("user", foreign_id).get("id")
    assert _doc(client, project, [{"label": "Чужой", "user_id": uid}]).json()["detail"] == "assignee_not_found"


def test_only_assigned_user_or_owner_can_sign_a_staff_visa(client, make_client, session_factory):
    project = _setup(client)
    colleague = add_colleague(session_factory, role="foreman")
    add_colleague(session_factory, email="c@x.ru", role="buyer")
    doc = _doc(client, project, [{"label": "Прораб", "user_id": colleague}]).json()
    visa = doc["visas"][0]["id"]
    buyer = make_client()
    login(buyer, "c@x.ru")
    assert buyer.post(f"/proj-docs/{doc['id']}/visas/{visa}/decide", json={"decision": "approved"}).json()["detail"] == "not_your_visa"
    foreman = make_client()
    login(foreman, "b@x.ru")
    assert foreman.post(f"/proj-docs/{doc['id']}/visas/{visa}/decide", json={"decision": "approved"}).json()["status"] == "approved"


def test_customer_sees_docs_and_downloads_only_his_project(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    doc = _doc(client, project, [{"label": "Заказчик", "side": "customer"}]).json()
    other_project = client.post("/projects", json={"name": "Баня"}).json()["id"]
    foreign = _doc(client, other_project, [{"label": "X"}], title="Чужой").json()
    anon = make_client()
    data = anon.get(f"/public/customer/{token}").json()
    assert [d["id"] for d in data["docs"]] == [doc["id"]]
    assert "user_id" not in data["docs"][0]["visas"][0]
    assert anon.get(data["docs"][0]["url"]).content == PDF
    assert anon.get(f"/public/customer/{token}/docs/{foreign['id']}/file").status_code == 404
    assert anon.get(f"/proj-docs/{doc['id']}/file").status_code == 401


def test_delete_removes_file_and_other_org_is_blocked(client, make_client, storage_dir):
    project = _setup(client)
    doc = _doc(client, project, [{"label": "A"}]).json()
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(doc["url"]).status_code == 404
    assert other.post(f"/proj-docs/{doc['id']}/release").status_code in (403, 404)
    assert client.delete(f"/proj-docs/{doc['id']}").status_code == 204
    assert [p for p in storage_dir.rglob("*") if p.is_file()] == []
    assert client.get(f"/projects/{project}/proj-docs").json() == []
