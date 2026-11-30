from app.models import Organization
from tests.helpers import register


def test_projects_require_login(client):
    assert client.get("/projects").status_code == 401
    assert client.post("/projects", json={"name": "X"}).status_code == 401


def test_create_list_get_patch_project(client):
    register(client)
    created = client.post(
        "/projects",
        json={"name": "Дом на Ленина", "address": "Екатеринбург", "start_date": "2026-11-01"},
    )
    assert created.status_code == 201
    project = created.json()
    assert project["status"] == "planning"
    assert project["start_date"] == "2026-11-01"

    assert [p["name"] for p in client.get("/projects").json()] == ["Дом на Ленина"]
    assert client.get(f"/projects/{project['id']}").json()["address"] == "Екатеринбург"

    patched = client.patch(f"/projects/{project['id']}", json={"status": "in_progress"})
    assert patched.status_code == 200
    assert patched.json()["status"] == "in_progress"
    assert patched.json()["name"] == "Дом на Ленина"


def test_invalid_status_rejected(client):
    register(client)
    assert client.post("/projects", json={"name": "X", "status": "bogus"}).status_code == 422


def test_start_plan_limits_projects_to_three(client):
    register(client)
    for i in range(3):
        assert client.post("/projects", json={"name": f"Объект {i}"}).status_code == 201
    blocked = client.post("/projects", json={"name": "Четвёртый"})
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "project_limit_reached"


def test_business_plan_has_higher_limit(client, session_factory):
    register(client)
    with session_factory() as db:
        org = db.query(Organization).one()
        org.plan = "business"
        db.commit()
    for i in range(5):
        assert client.post("/projects", json={"name": f"Объект {i}"}).status_code == 201
