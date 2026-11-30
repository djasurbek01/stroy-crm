from tests.helpers import register


def test_register_creates_owner_and_logs_in(client):
    response = register(client)
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "a@x.ru"
    assert body["role"] == "owner"
    assert body["plan"] == "start"
    assert "token" in response.cookies

    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "a@x.ru"


def test_register_duplicate_email_rejected(client):
    register(client)
    response = register(client)
    assert response.status_code == 409
    assert response.json()["detail"] == "email_taken"


def test_register_short_password_rejected(client):
    assert register(client, password="123").status_code == 422


def test_login_and_logout(client, make_client):
    register(client)
    other = make_client()
    bad = other.post("/auth/login", json={"email": "a@x.ru", "password": "wrong"})
    assert bad.status_code == 401

    ok = other.post("/auth/login", json={"email": "a@x.ru", "password": "secret123"})
    assert ok.status_code == 200
    assert other.get("/auth/me").status_code == 200

    other.post("/auth/logout")
    assert other.get("/auth/me").status_code == 401


def test_me_requires_login(client):
    assert client.get("/auth/me").status_code == 401
