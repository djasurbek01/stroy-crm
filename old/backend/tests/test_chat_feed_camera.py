import json

from tests.helpers import add_colleague, login, register


def _setup(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]


# --- чат ---

def test_staff_and_customer_talk_in_one_chat(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    anon = make_client()
    assert client.post(f"/projects/{project}/chat", json={"body": "Привезём арматуру во вторник"}).status_code == 201
    sent = anon.post(f"/public/customer/{token}/chat", json={"body": "Хорошо, жду", "name": "Анна"})
    assert sent.status_code == 201 and sent.json()["side"] == "customer" and sent.json()["author"] == "Анна"
    inside = client.get(f"/projects/{project}/chat").json()
    assert [m["body"] for m in inside["messages"]] == ["Привезём арматуру во вторник", "Хорошо, жду"]
    outside = anon.get(f"/public/customer/{token}/chat").json()["messages"]
    assert [m["side"] for m in outside] == ["staff", "customer"]


def test_polling_returns_only_new_messages(client):
    project = _setup(client)
    first = client.post(f"/projects/{project}/chat", json={"body": "раз"}).json()["id"]
    client.post(f"/projects/{project}/chat", json={"body": "два"})
    got = client.get(f"/projects/{project}/chat", params={"after": first}).json()["messages"]
    assert [m["body"] for m in got] == ["два"]


def test_empty_and_huge_messages_are_refused(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    assert client.post(f"/projects/{project}/chat", json={"body": "   "}).status_code == 422
    assert client.post(f"/projects/{project}/chat", json={"body": "я" * 2001}).status_code == 422
    assert make_client().post(f"/public/customer/{token}/chat", json={"body": ""}).status_code == 422


def test_unread_counts_customer_messages_until_seen(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    anon = make_client()
    anon.post(f"/public/customer/{token}/chat", json={"body": "вопрос 1"})
    last = anon.post(f"/public/customer/{token}/chat", json={"body": "вопрос 2"}).json()["id"]
    assert client.get(f"/projects/{project}/chat").json()["unread"] == 2
    assert client.post(f"/projects/{project}/chat/seen", json={"last_id": last}).status_code == 204
    again = client.get(f"/projects/{project}/chat").json()
    assert again["unread"] == 0 and again["last_seen_id"] == last
    client.post(f"/projects/{project}/chat/seen", json={"last_id": 0})  # назад не откатывается
    assert client.get(f"/projects/{project}/chat").json()["last_seen_id"] == last


def test_chat_is_closed_for_strangers_and_other_projects(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    client.post(f"/projects/{project}/chat", json={"body": "секрет"})
    other_project = client.post("/projects", json={"name": "Баня"}).json()["id"]
    other_token = client.post(f"/projects/{other_project}/customer-link").json()["token"]
    anon = make_client()
    assert anon.get(f"/projects/{project}/chat").status_code == 401
    assert anon.get(f"/public/customer/{other_token}/chat").json()["messages"] == []  # чужая переписка не видна
    assert anon.get("/public/customer/nope/chat").status_code == 404
    client.delete(f"/projects/{project}/customer-link")
    assert anon.post(f"/public/customer/{token}/chat", json={"body": "x"}).status_code == 404
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.get(f"/projects/{project}/chat").status_code == 404


# --- лента ---

def test_feed_records_real_actions_and_customer_sees_it(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    stage = client.post(f"/projects/{project}/stages", json={"name": "Фундамент"}).json()["id"]
    client.patch(f"/work-stages/{stage}", json={"percent": 100})
    client.patch(f"/work-stages/{stage}", json={"note": "без смены процента"})
    client.post(f"/projects/{project}/site-tasks", json={"title": "Согласовать цвет", "kind": "order"})
    texts = [e["text"] for e in client.get(f"/projects/{project}/activity").json()]
    assert any("Добавлен этап «Фундамент»" in t for t in texts)
    assert any("готовность 0% → 100%" in t and "завершён" in t for t in texts)
    assert any(t.startswith("Предписание: Согласовать цвет") for t in texts)
    assert sum("готовность" in t for t in texts) == 1  # правка заметки событие не создаёт
    public = make_client().get(f"/public/customer/{token}").json()["activity"]
    assert [e["text"] for e in public] == texts


def test_feed_covers_reports_documents_and_customer_actions(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    client.post(f"/projects/{project}/reports", files={"file": ("a.jpg", b"\xff\xd8\xff\xe0" + b"x" * 50, "image/jpeg")}, data={"caption": "Армирование"})
    doc = client.post(f"/projects/{project}/proj-docs", data={"title": "КР", "chain": json.dumps([{"label": "Заказчик", "side": "customer"}])},
                      files={"file": ("kr.pdf", b"%PDF-1.4", "application/pdf")}).json()
    anon = make_client()
    anon.post(f"/public/customer/{token}/docs/{doc['id']}/visas/{doc['visas'][0]['id']}/decide", json={"decision": "approved", "name": "Анна"})
    client.post(f"/proj-docs/{doc['id']}/release")
    texts = [e["text"] for e in client.get(f"/projects/{project}/activity").json()]
    for expected in ("Добавлено фото: Армирование", "Документ на визировании: КР", "Виза «Заказчик» подписана: КР", "Передано в работу: КР"):
        assert expected in texts, expected


def test_feed_is_isolated_between_organizations(client, make_client):
    project = _setup(client)
    client.post(f"/projects/{project}/stages", json={"name": "Фундамент"})
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.get(f"/projects/{project}/activity").status_code == 404


# --- камера ---

def test_camera_link_is_saved_and_shown_to_customer_only_when_public(client, make_client):
    project = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    anon = make_client()
    assert anon.get(f"/public/customer/{token}").json()["camera"] is None
    saved = client.put(f"/projects/{project}/camera", json={"url": "https://cam.example.ru/live/123", "label": "Въезд", "public": False})
    assert saved.json() == {"url": "https://cam.example.ru/live/123", "label": "Въезд", "public": False}
    assert anon.get(f"/public/customer/{token}").json()["camera"] is None  # пока не разрешено заказчику
    client.put(f"/projects/{project}/camera", json={"url": "https://cam.example.ru/live/123", "label": "Въезд", "public": True})
    assert anon.get(f"/public/customer/{token}").json()["camera"] == {"url": "https://cam.example.ru/live/123", "label": "Въезд"}
    client.put(f"/projects/{project}/camera", json={"url": None, "public": True})
    assert anon.get(f"/public/customer/{token}").json()["camera"] is None  # без ссылки показывать нечего


def test_only_https_camera_links_are_accepted(client):
    project = _setup(client)
    for bad in ("http://cam.ru/live", "javascript:alert(1)", "file:///etc/passwd", "https://", "https://a b.ru/x", "ftp://x.ru/y"):
        r = client.put(f"/projects/{project}/camera", json={"url": bad})
        assert r.status_code == 422 and r.json()["detail"] == "camera_url_invalid", bad


def test_accountant_can_read_but_not_change_camera_or_chat_is_open(client, make_client, session_factory):
    project = _setup(client)
    add_colleague(session_factory, role="accountant")
    acc = make_client()
    login(acc, "b@x.ru")
    assert acc.get(f"/projects/{project}/camera").status_code == 200
    assert acc.put(f"/projects/{project}/camera", json={"url": "https://x.ru/y"}).status_code == 403
    assert acc.post(f"/projects/{project}/chat", json={"body": "вопрос по счёту"}).status_code == 201
