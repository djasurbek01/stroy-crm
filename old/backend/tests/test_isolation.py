import pytest

from tests.helpers import register


@pytest.fixture()
def two_orgs(make_client):
    client_a = make_client()
    client_b = make_client()
    register(client_a, email="a@x.ru", org_name="Организация А")
    register(client_b, email="b@x.ru", org_name="Организация Б")
    return client_a, client_b


def test_projects_are_not_visible_to_other_org(two_orgs):
    client_a, client_b = two_orgs
    project_id = client_a.post("/projects", json={"name": "Секрет А"}).json()["id"]

    assert client_b.get("/projects").json() == []
    assert client_b.get(f"/projects/{project_id}").status_code == 404
    assert client_b.patch(f"/projects/{project_id}", json={"name": "Взлом"}).status_code == 404
    assert client_a.get(f"/projects/{project_id}").json()["name"] == "Секрет А"


def test_counterparties_are_not_visible_to_other_org(two_orgs):
    client_a, client_b = two_orgs
    item_id = client_a.post("/counterparties", json={"name": "Поставщик А"}).json()["id"]

    assert client_b.get("/counterparties").json() == []
    assert client_b.get(f"/counterparties/{item_id}").status_code == 404


def test_project_limit_is_counted_per_org(two_orgs):
    client_a, client_b = two_orgs
    for i in range(3):
        client_a.post("/projects", json={"name": f"А{i}"})
    assert client_a.post("/projects", json={"name": "лишний"}).status_code == 403
    assert client_b.post("/projects", json={"name": "Б1"}).status_code == 201
