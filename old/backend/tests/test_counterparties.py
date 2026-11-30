from tests.helpers import register


def test_counterparties_require_login(client):
    assert client.get("/counterparties").status_code == 401


def test_create_list_get_counterparty(client):
    register(client)
    created = client.post(
        "/counterparties",
        json={"name": "ООО Кирпич", "kind": "supplier", "inn": "6600000000", "phone": "+7 343 000-00-00"},
    )
    assert created.status_code == 201
    item = created.json()
    assert item["kind"] == "supplier"

    assert [c["name"] for c in client.get("/counterparties").json()] == ["ООО Кирпич"]
    assert client.get(f"/counterparties/{item['id']}").json()["inn"] == "6600000000"


def test_invalid_kind_rejected(client):
    register(client)
    assert client.post("/counterparties", json={"name": "X", "kind": "bogus"}).status_code == 422
