from datetime import date, timedelta

import pytest

from app import config
from app.models import User
from app.sec_models import TelegramOutbox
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
def deal(org):
    c = org["owner"]
    pipeline = c.get("/pipelines").json()[0]
    party = c.post("/counterparties", json={"name": "Иванов И.", "kind": "customer"}).json()["id"]
    return c.post("/deals", json={"pipeline_id": pipeline["id"], "title": "Баня из бруса", "counterparty_id": party, "address": "Сысерть", "amount": 1}).json()


ITEMS = [
    {"title": "Фундамент ленточный", "quantity": 1, "unit": "компл", "price": 250000},
    {"title": "Стены из бруса 150x150", "quantity": 24.5, "unit": "м²", "price": 8200.5},
]


def save(c, deal_id, items=None, **extra):
    body = {"items": ITEMS if items is None else items}
    body.update(extra)
    return c.put(f"/deals/{deal_id}/offer", json=body)


# --- позиции и сумма ---

def test_items_are_saved_and_budget_becomes_their_sum(org, deal):
    response = save(org["owner"], deal["id"], note="Оплата в 3 этапа", valid_until=(date.today() + timedelta(days=14)).isoformat())
    assert response.status_code == 200
    body = response.json()
    expected = 250000 + 24.5 * 8200.5
    assert [i["title"] for i in body["items"]] == ["Фундамент ленточный", "Стены из бруса 150x150"]
    assert body["items"][1]["total"] == pytest.approx(24.5 * 8200.5)
    assert body["amount"] == pytest.approx(expected, abs=0.01)  # бюджет сделки пересчитался
    assert body["offer_note"] == "Оплата в 3 этапа" and body["offer_shared"] is False
    assert any("Расчёт стоимости изменён" in e["text"] for e in body["events"])
    assert org["owner"].get(f"/deals/{deal['id']}").json()["amount"] == pytest.approx(expected, abs=0.01)


def test_saving_replaces_previous_items_and_empty_list_keeps_budget(org, deal):
    save(org["owner"], deal["id"])
    again = save(org["owner"], deal["id"], items=[{"title": "Только кровля", "quantity": 2, "unit": "шт", "price": 100}]).json()
    assert [i["title"] for i in again["items"]] == ["Только кровля"] and again["amount"] == 200
    cleared = save(org["owner"], deal["id"], items=[]).json()
    assert cleared["items"] == [] and cleared["amount"] == 200  # пустой расчёт бюджет не обнуляет


def test_item_validation(org, deal):
    c = org["owner"]
    assert save(c, deal["id"], items=[{"title": "  ", "price": 1}]).status_code == 422
    assert save(c, deal["id"], items=[{"title": "X", "quantity": 0, "price": 1}]).status_code == 422
    assert save(c, deal["id"], items=[{"title": "X", "quantity": -3, "price": 1}]).status_code == 422
    assert save(c, deal["id"], items=[{"title": "X", "price": -1}]).status_code == 422
    assert save(c, deal["id"], items=[{"title": "X" * 400, "price": 1}]).status_code == 422
    assert save(c, deal["id"], items=[{"title": f"П{i}", "price": 1} for i in range(201)]).status_code == 422
    assert save(c, deal["id"], items=[{"title": "X", "price": 1}] * 200).status_code == 200
    assert c.put("/deals/99999/offer", json={"items": []}).status_code == 404


def test_money_is_exact_with_decimals(org, deal):
    body = save(org["owner"], deal["id"], items=[{"title": "А", "quantity": 3, "price": 0.1}, {"title": "Б", "quantity": 3, "price": 0.2}]).json()
    assert body["amount"] == 0.9  # без ошибок двоичных дробей (0.1*3+0.2*3 в float дало бы 0.9000000000000001)


# --- права и изоляция ---

def test_only_sales_roles_edit_the_offer(org, deal):
    assert save(org["foreman"], deal["id"]).status_code == 403
    assert save(org["manager"], deal["id"]).status_code == 200
    assert org["foreman"].post(f"/deals/{deal['id']}/offer/share").status_code == 403
    assert org["foreman"].get(f"/deals/{deal['id']}").status_code == 200  # смотреть расчёт можно


def test_offer_of_another_company_is_not_reachable(org, deal, make_client):
    save(org["owner"], deal["id"])
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert save(stranger, deal["id"]).status_code == 404
    assert stranger.post(f"/deals/{deal['id']}/offer/share").status_code == 404
    assert stranger.post(f"/deals/{deal['id']}/offer/unshare").status_code == 404
    assert make_client().get(f"/public/offers/{token}").status_code == 200  # ссылку знает тот, кому её дали


# --- ссылка для клиента ---

def test_cannot_share_an_empty_offer(org, deal):
    assert org["owner"].post(f"/deals/{deal['id']}/offer/share").status_code == 409


def test_public_offer_shows_everything_the_client_needs_and_nothing_internal(org, deal, make_client):
    c = org["owner"]
    c.put("/company", json={"phone": "+7 343 000-00-00", "email": "info@stroy.ru", "details": "ИНН 6600000000"})
    save(c, deal["id"], note="Срок работ 90 дней", valid_until=(date.today() + timedelta(days=10)).isoformat())
    shared = c.post(f"/deals/{deal['id']}/offer/share").json()
    assert shared["path"] == f"/offer.html?t={shared['token']}" and c.get(f"/deals/{deal['id']}").json()["offer_shared"] is True
    assert c.post(f"/deals/{deal['id']}/offer/share").json()["token"] == shared["token"]  # повторно ссылка та же

    offer = make_client().get(f"/public/offers/{shared['token']}")
    assert offer.status_code == 200
    body = offer.json()
    assert body["company"] == {"name": "Стройка А", "phone": "+7 343 000-00-00", "email": "info@stroy.ru", "details": "ИНН 6600000000"}
    assert body["title"] == "Баня из бруса" and body["address"] == "Сысерть" and body["client"] == "Иванов И."
    assert body["total"] == pytest.approx(250000 + 24.5 * 8200.5) and len(body["items"]) == 2
    assert body["note"] == "Срок работ 90 дней" and body["expired"] is False and body["accepted_at"] is None
    leaked = set(body) & {"id", "organization_id", "responsible_id", "events", "todos", "offer_token", "amount"}
    assert leaked == set()  # внутренние данные клиенту не отдаются
    assert "events" not in offer.text and "todos" not in offer.text


def test_unknown_or_disabled_links_do_not_work(org, deal, make_client):
    anon = make_client()
    assert anon.get("/public/offers/nope").status_code == 404
    assert anon.get("/public/offers/" + "x" * 100).status_code == 404
    assert anon.post("/public/offers/nope/accept", json={}).status_code == 404
    save(org["owner"], deal["id"])
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    assert org["owner"].post(f"/deals/{deal['id']}/offer/unshare").status_code == 204
    assert anon.get(f"/public/offers/{token}").status_code == 404
    assert org["owner"].get(f"/deals/{deal['id']}").json()["offer_shared"] is False


def test_deleted_deal_offer_stops_working(org, deal, make_client):
    save(org["owner"], deal["id"])
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    org["owner"].delete(f"/deals/{deal['id']}")
    assert make_client().get(f"/public/offers/{token}").status_code == 404
    org["owner"].post(f"/trash/deals/{deal['id']}/restore")
    assert make_client().get(f"/public/offers/{token}").status_code == 200


# --- «Принимаю» ---

def test_client_accepts_the_offer_once_and_team_is_told(org, deal, make_client, session_factory, monkeypatch):
    monkeypatch.setattr(config, "TG_TOKEN", "t")
    with session_factory() as db:
        for u in db.query(User).all():
            u.telegram_chat_id = 1000 + u.id
        db.commit()
    save(org["owner"], deal["id"])
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    anon = make_client()
    accepted = anon.post(f"/public/offers/{token}/accept", json={"name": "Иван", "comment": "Согласен, начинаем весной"})
    assert accepted.status_code == 200 and accepted.json()["already"] is False

    detail = org["owner"].get(f"/deals/{deal['id']}").json()
    assert detail["offer_accepted_at"] is not None
    assert any("Иван принял(а) коммерческое предложение" in e["text"] and "начинаем весной" in e["text"] for e in detail["events"])
    with session_factory() as db:
        texts = [r.text for r in db.query(TelegramOutbox)]
        chats = {r.chat_id for r in db.query(TelegramOutbox)}
        roles = {u.role: 1000 + u.id for u in db.query(User)}
    assert texts and all(t == "Клиент принял предложение: Баня из бруса" for t in texts)
    assert roles["foreman"] not in chats and roles["owner"] in chats

    again = anon.post(f"/public/offers/{token}/accept", json={})
    assert again.json()["already"] is True and again.json()["accepted_at"] == accepted.json()["accepted_at"]
    with session_factory() as db:
        assert db.query(TelegramOutbox).count() == len(texts)  # повторное нажатие команду не дёргает
    assert anon.get(f"/public/offers/{token}").json()["accepted_at"] is not None


def test_expired_offer_cannot_be_accepted(org, deal, make_client):
    save(org["owner"], deal["id"], valid_until=(date.today() - timedelta(days=1)).isoformat())
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    anon = make_client()
    assert anon.get(f"/public/offers/{token}").json()["expired"] is True
    assert anon.post(f"/public/offers/{token}/accept", json={}).status_code == 409


def test_public_offer_endpoints_are_rate_limited(org, deal, make_client):
    save(org["owner"], deal["id"])
    token = org["owner"].post(f"/deals/{deal['id']}/offer/share").json()["token"]
    anon = make_client()
    codes = [anon.post(f"/public/offers/{token}/accept", json={}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]


def test_offer_page_is_served_and_embeddable(client):
    page = client.get("/offer.html")
    assert page.status_code == 200 and "offer-root" in page.text
    assert "frame-ancestors *" in page.headers["content-security-policy"]
    assert client.get("/js/offer.js").status_code == 200


# --- реквизиты ---

def test_company_details_owner_only(org):
    assert org["owner"].put("/company", json={"phone": "+7 900 000-00-00"}).status_code == 200
    assert org["manager"].get("/company").json()["phone"] == "+7 900 000-00-00"
    assert org["manager"].put("/company", json={"phone": "x"}).status_code == 403
    assert org["foreman"].get("/company").status_code == 403
    assert org["owner"].put("/company", json={"details": "x" * 3000}).status_code == 422
