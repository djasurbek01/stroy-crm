from datetime import timedelta

import pytest

from app import config, leads, telegram, telegram_poll
from app.crm_models import Deal
from app.models import User
from app.sec_models import TelegramLead, TelegramOutbox
from app.security import hash_password
from tests.helpers import login, register


@pytest.fixture()
def org(client, session_factory, make_client):
    register(client)
    org_id = client.get("/auth/me").json()["organization_id"]
    clients = {"owner": client}
    with session_factory() as db:
        for role in ("manager", "foreman"):
            db.add(User(organization_id=org_id, email=f"{role}@x.ru", password_hash=hash_password("secret123"), name=role.title(), role=role))
        db.commit()
    for role in ("manager", "foreman"):
        c = make_client()
        login(c, f"{role}@x.ru")
        clients[role] = c
    return clients


@pytest.fixture()
def key(org):
    return org["owner"].get("/leads/settings").json()["key"]


def send(c, key, **body):
    payload = {"name": "Иван Петров", "phone": "+7 900 123-45-67", "message": "Хочу баню из бруса 6x4"}
    payload.update(body)
    return c.post(f"/public/leads/{key}", json=payload)


# --- ссылка приёма ---

def test_settings_create_stable_key_and_rotation(org, make_client):
    first = org["owner"].get("/leads/settings").json()
    assert first["key"] and first["form_path"] == f"/lead.html?k={first['key']}"
    assert first["form_url"] == ""  # адрес сайта не задан: полный адрес интерфейс достроит сам, а не отдаст «голый» путь
    assert f'src="/lead.html?k={first["key"]}"' in first["iframe"]
    assert org["manager"].get("/leads/settings").json()["key"] == first["key"]  # у всех одна и та же, пока её не заменили

    anon = make_client()
    assert send(anon, first["key"]).status_code == 202
    assert org["manager"].post("/leads/settings/rotate").status_code == 403  # менять ссылку может только владелец
    new = org["owner"].post("/leads/settings/rotate").json()
    assert new["key"] != first["key"]
    assert send(anon, first["key"]).status_code == 404  # старая ссылка больше не работает
    assert send(anon, new["key"]).status_code == 202
    assert org["foreman"].get("/leads/settings").status_code == 403


def test_telegram_link_appears_only_when_bot_is_configured(org, monkeypatch):
    assert org["owner"].get("/leads/settings").json()["telegram_url"] == ""
    monkeypatch.setattr(config, "TG_TOKEN", "t")
    monkeypatch.setattr(config, "TG_BOT", "stroy_bot")
    url = org["owner"].get("/leads/settings").json()["telegram_url"]
    assert url.startswith("https://t.me/stroy_bot?start=lead_")


# --- публичная заявка ---

def test_public_lead_goes_to_unsorted_not_to_the_board_or_stats(org, key, make_client):
    anon = make_client()
    assert send(anon, key).status_code == 202
    owner = org["owner"]
    assert owner.get("/deals").json() == []  # на доске его нет
    waiting = owner.get("/deals", params={"unsorted": "true"}).json()
    assert len(waiting) == 1 and waiting[0]["title"] == "Заявка: Иван Петров"
    assert waiting[0]["source"] == "site" and waiting[0]["unsorted"] is True

    detail = owner.get(f"/deals/{waiting[0]['id']}").json()
    texts = [e["text"] for e in detail["events"]]
    assert any("Хочу баню из бруса" in t for t in texts) and any("Сайт" in t and "+7 900 123-45-67" in t for t in texts)
    party = owner.get("/counterparties").json()[0]
    assert party["name"] == "Иван Петров" and party["phone"] == "+7 900 123-45-67" and party["kind"] == "customer"

    assert owner.get("/analytics/funnel").json()["totals"]["deals"] == 0  # неразобранное в воронку не считается
    home = owner.get("/home").json()
    assert home["deals"]["open"] == 0 and home["deals"]["unsorted"] == 1


def test_validation_and_honeypot(org, key, make_client):
    anon = make_client()
    assert send(anon, key, phone="", message="только текст").status_code == 422
    assert send(anon, key, phone="12").status_code == 422
    assert send(anon, key, phone="", email="a@b.ru", message="по почте").status_code == 202
    assert send(anon, key, name="x" * 500).status_code == 422
    assert send(anon, key, message="x" * 3000).status_code == 422
    before = len(org["owner"].get("/deals", params={"unsorted": "true"}).json())
    bot = send(anon, key, website="http://spam.example")
    assert bot.status_code == 202 and bot.json() == {"ok": True}  # бот ничего не узнаёт
    assert len(org["owner"].get("/deals", params={"unsorted": "true"}).json()) == before
    assert send(anon, "no-such-key").status_code == 404
    assert send(anon, "x" * 100).status_code == 404


def test_public_endpoint_is_rate_limited_per_address(org, key, make_client):
    anon = make_client()
    codes = [send(anon, key, phone=f"+7 900 000-00-{i:02d}").status_code for i in range(8)]
    assert codes[:6] == [202] * 6 and codes[6:] == [429, 429]


def test_same_person_within_a_day_is_one_deal_with_a_note(org, key, make_client, session_factory):
    anon = make_client()
    send(anon, key, phone="+7 (900) 123-45-67", message="Первая заявка")
    send(anon, key, phone="8 900 123 45 67", message="Хочу ещё и гараж")  # тот же номер, другая запись
    waiting = org["owner"].get("/deals", params={"unsorted": "true"}).json()
    assert len(waiting) == 1
    events = [e["text"] for e in org["owner"].get(f"/deals/{waiting[0]['id']}").json()["events"]]
    assert any("Повторная заявка" in t and "гараж" in t for t in events)
    assert len(org["owner"].get("/counterparties").json()) == 1

    send(anon, key, phone="+7 911 000-00-00", name="Другой", message="Другой человек")
    assert len(org["owner"].get("/deals", params={"unsorted": "true"}).json()) == 2

    with session_factory() as db:  # через сутки это уже новая заявка
        for deal in db.query(Deal).all():
            deal.created_at = deal.created_at - timedelta(hours=30)
        db.commit()
    send(anon, key, phone="+7 900 123-45-67", message="Новая заявка через два дня")
    assert len(org["owner"].get("/deals", params={"unsorted": "true"}).json()) == 3


def test_phone_normalisation():
    assert leads.normalize_phone("+7 (900) 123-45-67") == leads.normalize_phone("8 900 123 45 67") == "9001234567"
    assert leads.normalize_phone("9001234567") == "9001234567"
    assert leads.find_phone_in_text("Звоните мне +7 900 123-45-67 после шести") == "+7 900 123-45-67"
    assert leads.find_phone_in_text("без номера") == ""


# --- принять и отклонить ---

def test_accept_moves_lead_to_the_board_with_a_responsible(org, key, make_client):
    send(make_client(), key)
    lead = org["owner"].get("/deals", params={"unsorted": "true"}).json()[0]
    manager_id = org["manager"].get("/auth/me").json()["id"]
    accepted = org["manager"].post(f"/deals/{lead['id']}/accept", json={"responsible_id": manager_id})
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["unsorted"] is False and body["responsible_id"] == manager_id
    assert body["events"][0]["text"] == "Заявка принята в работу"
    assert [d["id"] for d in org["owner"].get("/deals").json()] == [lead["id"]]
    assert org["owner"].get("/deals", params={"unsorted": "true"}).json() == []
    assert org["owner"].get("/analytics/funnel").json()["totals"]["deals"] == 1
    assert org["owner"].post(f"/deals/{lead['id']}/accept", json={}).status_code == 409  # уже принята


def test_accept_validation_and_permissions(org, key, make_client):
    send(make_client(), key)
    lead = org["owner"].get("/deals", params={"unsorted": "true"}).json()[0]
    assert org["foreman"].post(f"/deals/{lead['id']}/accept", json={}).status_code == 403
    assert org["foreman"].post(f"/deals/{lead['id']}/reject", json={}).status_code == 403
    assert org["owner"].post(f"/deals/{lead['id']}/accept", json={"responsible_id": 9999}).status_code == 404
    assert org["owner"].post(f"/deals/{lead['id']}/accept", json={"stage_id": 9999}).status_code == 404
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.post(f"/deals/{lead['id']}/accept", json={}).status_code == 404
    regular = org["owner"].post("/deals", json={"pipeline_id": org["owner"].get("/pipelines").json()[0]["id"], "title": "Обычная"}).json()
    assert org["owner"].post(f"/deals/{regular['id']}/accept", json={}).status_code == 409


def test_reject_closes_the_lead_as_lost(org, key, make_client):
    send(make_client(), key)
    lead = org["owner"].get("/deals", params={"unsorted": "true"}).json()[0]
    assert org["manager"].post(f"/deals/{lead['id']}/reject", json={"reason": "Не наш район"}).status_code == 204
    assert org["owner"].get("/deals", params={"unsorted": "true"}).json() == []
    closed = org["owner"].get(f"/deals/{lead['id']}").json()
    assert closed["state"] == "lost" and any("Не наш район" in e["text"] for e in closed["events"])
    assert org["owner"].get("/analytics/funnel").json()["totals"]["lost"] == 1


def test_new_lead_notifies_owner_and_manager_but_not_foreman(org, key, make_client, session_factory, monkeypatch):
    monkeypatch.setattr(config, "TG_TOKEN", "t")
    with session_factory() as db:
        for u in db.query(User).all():
            u.telegram_chat_id = 1000 + u.id
        db.commit()
    send(make_client(), key)
    with session_factory() as db:
        rows = db.query(TelegramOutbox).all()
        recipients = {r.chat_id: r.text for r in rows}
        by_role = {u.role: 1000 + u.id for u in db.query(User).all()}
    assert set(recipients) == {by_role["owner"], by_role["manager"]}
    assert all(t.startswith("Новая заявка: Иван Петров") for t in recipients.values())


# --- публичная страница и безопасность ---

def test_lead_page_can_be_embedded_but_the_app_cannot(client):
    page = client.get("/lead.html")
    assert page.status_code == 200 and "lead-form" in page.text
    assert "frame-ancestors *" in page.headers["content-security-policy"]
    assert "x-frame-options" not in page.headers
    app_page = client.get("/")
    assert "frame-ancestors 'none'" in app_page.headers["content-security-policy"] and app_page.headers["x-frame-options"] == "DENY"
    assert client.get("/js/lead.js").status_code == 200


def test_public_form_accepts_posts_from_other_sites(org, key, make_client):
    anon = make_client()
    other_site = send(anon, key)  # без Origin
    assert other_site.status_code == 202
    cross = anon.post(f"/public/leads/{key}", json={"name": "Сайт клиента", "phone": "+7 900 555-44-33"}, headers={"origin": "https://client-site.example"})
    assert cross.status_code == 202  # форму можно отправлять со страницы на чужом сайте
    assert anon.post("/projects", json={"name": "X"}, headers={"origin": "https://client-site.example"}).status_code in (401, 403)


# --- Telegram-бот ---

@pytest.fixture()
def bot(monkeypatch):
    monkeypatch.setattr(config, "TG_TOKEN", "t")
    monkeypatch.setattr(config, "TG_BOT", "stroy_bot")


def update(text, chat=555, first="Анна", username="anna_k"):
    return {"message": {"text": text, "chat": {"id": chat}, "from": {"first_name": first, "last_name": "Смирнова", "username": username}}}


def outbox(session_factory):
    with session_factory() as db:
        return [(r.chat_id, r.text) for r in db.query(TelegramOutbox).order_by(TelegramOutbox.id)]


def test_telegram_client_becomes_a_lead(org, key, bot, session_factory):
    with session_factory() as db:
        telegram_poll.handle_update(db, update(f"/start lead_{key}"))
    assert outbox(session_factory)[-1][0] == 555 and "Опишите, что нужно построить" in outbox(session_factory)[-1][1]
    with session_factory() as db:
        telegram_poll.handle_update(db, update("Нужен дом 120 м2 в Берёзовском, мой номер 8 900 777-66-55"))
    waiting = org["owner"].get("/deals", params={"unsorted": "true"}).json()
    assert len(waiting) == 1 and waiting[0]["source"] == "telegram" and waiting[0]["title"] == "Заявка: Анна Смирнова"
    party = org["owner"].get("/counterparties").json()[0]
    assert party["phone"] == "8 900 777-66-55"
    events = [e["text"] for e in org["owner"].get(f"/deals/{waiting[0]['id']}").json()["events"]]
    assert any("Telegram" in t and "@anna_k" in t for t in events) and any("дом 120" in t for t in events)
    assert "Заявка принята" in outbox(session_factory)[-1][1]


def test_telegram_stranger_without_the_link_is_ignored(org, key, bot, session_factory):
    with session_factory() as db:
        telegram_poll.handle_update(db, update("Привет, я просто пишу боту"))
        telegram_poll.handle_update(db, update("/start lead_wrong-key"))
    assert org["owner"].get("/deals", params={"unsorted": "true"}).json() == []
    assert "больше не работает" in outbox(session_factory)[-1][1]
    with session_factory() as db:
        assert db.query(TelegramLead).count() == 0


def test_telegram_staff_linking_still_works_next_to_lead_intake(org, bot, session_factory):
    code = org["owner"].post("/telegram/link").json()["link"].split("start=")[1]
    with session_factory() as db:
        telegram_poll.handle_update(db, update(f"/start {code}", chat=777))
    assert org["owner"].get("/telegram/status").json()["linked"] is True
    with session_factory() as db:
        telegram_poll.handle_update(db, update("просто текст от сотрудника", chat=777))
    assert org["owner"].get("/deals", params={"unsorted": "true"}).json() == []  # сотрудник заявок не создаёт


def test_telegram_lead_messages_are_rate_limited(org, key, bot, session_factory):
    with session_factory() as db:
        telegram_poll.handle_update(db, update(f"/start lead_{key}"))
    for i in range(14):
        with session_factory() as db:
            telegram_poll.handle_update(db, update(f"Сообщение {i}, телефон 900 000 00 {i:02d}"))
    with session_factory() as db:
        assert db.query(Deal).count() <= 10  # дальше десяти в час бот не принимает


def test_full_urls_use_the_configured_site_address(org, monkeypatch):
    monkeypatch.setattr(config, "BASE_URL", "https://crm.example.ru")
    cfg = org["owner"].get("/leads/settings").json()
    assert cfg["form_url"] == f"https://crm.example.ru/lead.html?k={cfg['key']}"
    assert f'src="https://crm.example.ru/lead.html?k={cfg["key"]}"' in cfg["iframe"]
