from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import config, purge
from app.models import User
from app.sec_models import AuditEvent
from app.security import hash_password
from tests.helpers import login, register, upload_document
from tests.test_payments import out_doc, statement, upload


def naive_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture()
def org(client, session_factory, make_client):
    register(client)
    owner = client.get("/auth/me").json()["organization_id"]
    clients = {"owner": client}
    with session_factory() as db:
        for role in ("manager", "foreman", "buyer", "accountant"):
            db.add(User(organization_id=owner, email=f"{role}@x.ru", password_hash=hash_password("secret123"), name=role.title(), role=role))
        db.commit()
    for role in ("manager", "foreman", "buyer", "accountant"):
        c = make_client()
        login(c, f"{role}@x.ru")
        clients[role] = c
    return clients


def make_deal(c, title="Дом Иванова", **extra):
    pipeline = c.get("/pipelines").json()[0]
    return c.post("/deals", json={"pipeline_id": pipeline["id"], "title": title, **extra}).json()


# --- удаление и корзина ---

def test_deleted_deal_disappears_everywhere_and_comes_back(client):
    register(client)
    deal = make_deal(client)
    assert client.delete(f"/deals/{deal['id']}").status_code == 204

    assert client.get(f"/deals/{deal['id']}").status_code == 404
    assert client.get("/deals").json() == []
    assert client.get("/search", params={"q": "иванов"}).json()["deals"] == []
    assert client.get("/home").json()["deals"]["open"] == 0
    assert client.get("/analytics/funnel").json()["totals"]["deals"] == 0
    assert client.patch(f"/deals/{deal['id']}", json={"title": "x"}).status_code == 404
    assert client.delete(f"/deals/{deal['id']}").status_code == 404  # второй раз: уже в корзине

    trash = client.get("/trash").json()
    assert [(t["entity"], t["id"], t["title"]) for t in trash] == [("deals", deal["id"], "Дом Иванова")]
    assert client.post(f"/trash/deals/{deal['id']}/restore").status_code == 204
    assert client.get(f"/deals/{deal['id']}").json()["title"] == "Дом Иванова"
    assert client.get("/trash").json() == []


def test_every_deletable_kind_goes_to_trash_and_restores(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Кирпич"}).json()["id"]
    contract = client.post(f"/projects/{project}/contracts", json={"title": "Поставка"}).json()["id"]
    purchase = client.post(f"/projects/{project}/purchases", json={"item": "Кирпич"}).json()["id"]
    document = upload_document(client, project, title="Акт").json()["id"]
    for path in (f"/counterparties/{party}", f"/contracts/{contract}", f"/purchases/{purchase}", f"/documents/{document}"):
        assert client.delete(path).status_code == 204, path
        assert client.delete(path).status_code == 404, path
    assert {t["entity"] for t in client.get("/trash").json()} == {"contacts", "contracts", "purchases", "documents"}
    assert client.get("/counterparties").json() == [] and client.get("/contracts").json() == []
    assert client.get("/purchases").json() == [] and client.get("/documents").json() == []
    assert client.get(f"/documents/{document}/download").status_code == 404
    for item in client.get("/trash").json():
        assert client.post(f"/trash/{item['entity']}/{item['id']}/restore").status_code == 204
    assert len(client.get("/documents").json()) == 1 and len(client.get("/contracts").json()) == 1


def test_trash_and_restore_are_owner_only_and_isolated(org, make_client):
    deal = make_deal(org["owner"])
    org["owner"].delete(f"/deals/{deal['id']}")
    for role in ("manager", "foreman", "buyer", "accountant"):
        assert org[role].get("/trash").status_code == 403
        assert org[role].post(f"/trash/deals/{deal['id']}/restore").status_code == 403
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.get("/trash").json() == []
    assert stranger.post(f"/trash/deals/{deal['id']}/restore").status_code == 404
    assert stranger.post("/trash/planets/1/restore").status_code == 404
    assert org["owner"].post(f"/trash/deals/{deal['id']}/restore").status_code == 204
    assert org["owner"].post(f"/trash/deals/{deal['id']}/restore").status_code == 404  # уже не в корзине


def test_who_may_delete_what(org):
    deal = make_deal(org["owner"])
    assert org["foreman"].delete(f"/deals/{deal['id']}").status_code == 403
    assert org["buyer"].delete(f"/deals/{deal['id']}").status_code == 403
    assert org["manager"].delete(f"/deals/{deal['id']}").status_code == 204

    project = org["owner"].post("/projects", json={"name": "Дом"}).json()["id"]
    contract = org["owner"].post(f"/projects/{project}/contracts", json={"title": "Д"}).json()["id"]
    assert org["foreman"].delete(f"/contracts/{contract}").status_code == 403
    assert org["buyer"].delete(f"/contracts/{contract}").status_code == 204

    purchase = org["owner"].post(f"/projects/{project}/purchases", json={"item": "П"}).json()["id"]
    assert org["accountant"].delete(f"/purchases/{purchase}").status_code == 403
    assert org["foreman"].delete(f"/purchases/{purchase}").status_code == 204


def test_documents_only_creator_or_owner_may_delete(org):
    project = org["owner"].post("/projects", json={"name": "Дом"}).json()["id"]
    mine = upload_document(org["foreman"], project, title="Фото прораба").json()["id"]
    theirs = upload_document(org["owner"], project, title="Договор владельца").json()["id"]
    assert org["buyer"].delete(f"/documents/{mine}").status_code == 403
    assert org["foreman"].delete(f"/documents/{theirs}").status_code == 403
    assert org["foreman"].delete(f"/documents/{mine}").status_code == 204
    assert org["owner"].delete(f"/documents/{theirs}").status_code == 204


def test_invoice_with_payments_cannot_be_deleted(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО", "inn": "6600000001"}).json()["id"]
    invoice = upload_document(client, project, title="Счёт", doc_type="invoice", number="7", amount="1000", counterparty_id=party).json()
    upload(client, statement(out_doc("1000", purpose="по счёту № 7")))
    blocked = client.delete(f"/documents/{invoice['id']}")
    assert blocked.status_code == 409 and blocked.json()["detail"] == "document_has_payments"
    payment = client.get("/payments").json()[0]
    client.patch(f"/payments/{payment['id']}", json={"document_id": None})
    assert client.delete(f"/documents/{invoice['id']}").status_code == 204


def test_foreign_data_cannot_be_deleted(client, make_client):
    register(client)
    deal = make_deal(client)
    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.delete(f"/deals/{deal['id']}").status_code == 404
    assert client.get(f"/deals/{deal['id']}").status_code == 200


# --- журнал действий ---

def audit_of(c, **params):
    return c.get("/audit", params=params).json()


def test_audit_records_create_update_delete_restore_with_actor(org):
    owner = org["owner"]
    deal = make_deal(owner, amount=1000000)
    owner.patch(f"/deals/{deal['id']}", json={"amount": 1500000, "address": "Екб"})
    owner.delete(f"/deals/{deal['id']}")
    owner.post(f"/trash/deals/{deal['id']}/restore")

    events = audit_of(owner, entity="deal", entity_id=deal["id"])
    assert [e["action"] for e in reversed(events)] == ["create", "update", "delete", "restore"]
    created, updated, deleted, restored = reversed(events)
    assert created["summary"] == "Сделка «Дом Иванова» создан(а)" and created["user"]
    assert updated["details"]["changes"] == {"amount": [1000000, 1500000], "address": ["", "Екб"]}
    assert "сумма" in updated["summary"] and "адрес" in updated["summary"]
    assert deleted["summary"].endswith("удалён(а) в корзину") and restored["summary"].endswith("восстановлен(а) из корзины")
    assert all(e["entity_id"] == deal["id"] for e in events)


def test_audit_names_the_real_user_who_acted(org):
    deal = make_deal(org["owner"])
    org["manager"].patch(f"/deals/{deal['id']}", json={"title": "Дом Петрова"})
    last = audit_of(org["owner"], entity="deal", entity_id=deal["id"])[0]
    assert last["user"] == "Manager" and last["action"] == "update"
    assert last["details"]["changes"]["title"] == ["Дом Иванова", "Дом Петрова"]


def test_audit_skips_noops_and_noise(client):
    register(client)
    deal = make_deal(client, amount=100)
    before = len(audit_of(client))
    client.patch(f"/deals/{deal['id']}", json={"amount": 100})  # то же значение
    client.post(f"/deals/{deal['id']}/notes", json={"text": "заметка"})  # заметка идёт в ленту сделки, не в журнал
    assert len(audit_of(client)) == before


def test_audit_covers_money_documents_and_settings(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО", "inn": "6600000001"}).json()["id"]
    contract = client.post(f"/projects/{project}/contracts", json={"title": "Поставка", "amount": 1000}).json()["id"]
    client.patch(f"/contracts/{contract}", json={"amount": 2000, "status": "signed"})
    invoice = upload_document(client, project, title="Счёт", doc_type="invoice", number="7", amount="500", counterparty_id=party).json()
    client.post(f"/documents/{invoice['id']}/submit")
    upload(client, statement(out_doc("500", purpose="по счёту № 7")))
    client.get("/export.xlsx")
    client.put("/analytics/goal", json={"month": "2026-10", "amount": 5000000})

    summaries = [e["summary"] for e in audit_of(client, limit=100)]
    joined = "\n".join(summaries)
    assert "Договор «Поставка»: изменено: сумма, статус" in joined
    assert "Документ «Счёт»: изменено: статус" in joined
    assert "Загружена выписка: платежей 1, привязано к счетам 1" in joined
    assert "Выгрузка данных в Excel" in joined
    assert "План продаж на 2026-10: 0 → 5 000 000 ₽" in joined
    assert sum(1 for e in audit_of(client, entity="payment", limit=100) if e["action"] == "create") == 0  # платежи пачкой не пишутся


def test_audit_payment_relink_is_recorded(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    upload(client, statement(out_doc("700", purpose="аванс")))
    payment = client.get("/payments").json()[0]
    client.patch(f"/payments/{payment['id']}", json={"project_id": project})
    last = audit_of(client, entity="payment")[0]
    assert last["action"] == "update" and last["details"]["changes"]["project_id"] == [None, project]


def test_audit_is_owner_only_isolated_and_paged(org, make_client):
    for i in range(5):
        make_deal(org["owner"], title=f"Сделка {i}")
    for role in ("manager", "foreman", "buyer", "accountant"):
        assert org[role].get("/audit").status_code == 403
    page = org["owner"].get("/audit", params={"limit": 2})
    assert len(page.json()) == 2 and int(page.headers["x-total-count"]) >= 5
    second = org["owner"].get("/audit", params={"limit": 2, "offset": 2}).json()
    assert {e["id"] for e in page.json()}.isdisjoint({e["id"] for e in second})
    assert org["owner"].get("/audit", params={"limit": 5000}).status_code == 422

    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert [e for e in audit_of(stranger) if "Сделка" in e["summary"]] == []


def test_audit_filters(org):
    deal = make_deal(org["owner"])
    org["manager"].patch(f"/deals/{deal['id']}", json={"amount": 5})
    manager_id = org["manager"].get("/auth/me").json()["id"]
    by_user = audit_of(org["owner"], user_id=manager_id)
    assert by_user and all(e["user_id"] == manager_id for e in by_user)
    assert all(e["action"] == "update" for e in audit_of(org["owner"], action="update"))


def test_audit_is_written_in_same_transaction_as_the_action(client, session_factory):
    """Если действие откатилось, записи в журнале о нём быть не должно."""
    register(client)
    before = len(audit_of(client))
    assert client.post("/deals", json={"pipeline_id": 9999, "title": "Не создастся"}).status_code == 404
    assert len(audit_of(client)) == before
    with session_factory() as db:
        assert db.query(AuditEvent).filter(AuditEvent.summary.like("%Не создастся%")).count() == 0


# --- окончательная очистка ---

def test_purge_removes_only_expired_items_and_their_files(client, session_factory):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Старый"}).json()["id"]
    old_doc = upload_document(client, project, title="Старый акт", counterparty_id=party).json()["id"]
    new_doc = upload_document(client, project, title="Свежий акт").json()["id"]
    old_deal = make_deal(client, "Старая сделка", counterparty_id=party)["id"]
    new_deal = make_deal(client, "Свежая сделка")["id"]
    for path in (f"/documents/{old_doc}", f"/documents/{new_doc}", f"/deals/{old_deal}", f"/deals/{new_deal}", f"/counterparties/{party}"):
        assert client.delete(path).status_code == 204

    stored = list(Path(config.STORAGE_DIR).rglob("*.pdf"))
    assert len(stored) == 2

    from app.crm_models import Deal
    from app.doc_models import Document
    from app.models import Counterparty
    long_ago = naive_now() - timedelta(days=45)
    with session_factory() as db:
        for model, ids in ((Document, [old_doc]), (Deal, [old_deal]), (Counterparty, [party])):
            for row in db.query(model).filter(model.id.in_(ids)).execution_options(include_deleted=True):
                row.deleted_at = long_ago
        db.commit()

    with session_factory() as db:
        counts = purge.purge(db)
    assert counts == {"deals": 1, "documents": 1, "contracts": 0, "purchases": 0, "contacts": 1}

    assert len(list(Path(config.STORAGE_DIR).rglob("*.pdf"))) == 1  # файл старого акта удалён, свежего остался
    titles = {t["title"] for t in client.get("/trash").json()}
    assert titles == {"Свежий акт", "Свежая сделка"}
    assert client.post(f"/trash/documents/{old_doc}/restore").status_code == 404  # старое восстановить уже нельзя

    with session_factory() as db:
        assert purge.purge(db) == {"deals": 0, "documents": 0, "contracts": 0, "purchases": 0, "contacts": 0}


def test_purge_clears_references_instead_of_breaking_them(client, session_factory):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    contract = client.post(f"/projects/{project}/contracts", json={"title": "Договор"}).json()["id"]
    doc = upload_document(client, project, title="Акт", contract_id=contract).json()["id"]
    purchase = client.post(f"/projects/{project}/purchases", json={"item": "П", "contract_id": contract}).json()["id"]
    client.delete(f"/contracts/{contract}")

    from app.biz_models import Contract
    with session_factory() as db:
        for row in db.query(Contract).execution_options(include_deleted=True):
            row.deleted_at = naive_now() - timedelta(days=40)
        db.commit()
        assert purge.purge(db)["contracts"] == 1
    assert client.get(f"/documents/{doc}").json()["contract_id"] is None
    assert client.get("/purchases").json()[0]["contract_id"] is None and purchase


# --- страницы и поиск в базе ---

def test_paging_headers_and_limits(client):
    register(client)
    for i in range(7):
        client.post("/counterparties", json={"name": f"Контакт {i}"})
    page = client.get("/counterparties", params={"limit": 3, "offset": 2})
    assert [c["name"] for c in page.json()] == ["Контакт 2", "Контакт 3", "Контакт 4"]
    assert page.headers["x-total-count"] == "7"
    assert client.get("/counterparties", params={"limit": 0}).status_code == 422
    assert client.get("/counterparties", params={"limit": 1001}).status_code == 422
    assert client.get("/counterparties", params={"offset": -1}).status_code == 422
    assert len(client.get("/counterparties").json()) == 7


def test_search_is_case_insensitive_for_cyrillic_and_escapes_wildcards(client):
    register(client)
    pipeline = client.get("/pipelines").json()[0]["id"]
    for title in ("Дом ИВАНОВА", "Скидка 50% на баню", "Склад_2", "Обычная сделка"):
        client.post("/deals", json={"pipeline_id": pipeline, "title": title})
    titles = lambda q: sorted(d["title"] for d in client.get("/deals", params={"q": q}).json())
    assert titles("иванова") == ["Дом ИВАНОВА"]
    assert titles("ДОМ") == ["Дом ИВАНОВА"]
    assert titles("50%") == ["Скидка 50% на баню"]  # процент ищется буквально, а не «что угодно»
    assert titles("_2") == ["Склад_2"]
    assert titles("%") == ["Скидка 50% на баню"]
    assert titles("   ") != []
    assert titles("несуществующее") == []
    assert [c["name"] for c in client.get("/counterparties", params={"q": "нет"}).json()] == []


def test_housekeeping_trims_service_tables_but_never_the_audit_log(client, session_factory):
    from datetime import timedelta

    from app.sec_models import PasswordReset, RateEvent, TelegramOutbox

    register(client)
    now = naive_now()
    with session_factory() as db:
        db.add_all([
            RateEvent(bucket="login:ip", key="1.1.1.1", created_at=now - timedelta(days=5)),
            RateEvent(bucket="login:ip", key="2.2.2.2", created_at=now),
            TelegramOutbox(chat_id=1, text="давно отправлено", sent_at=now - timedelta(days=40), created_at=now - timedelta(days=40)),
            TelegramOutbox(chat_id=1, text="недавно отправлено", sent_at=now - timedelta(days=1)),
            TelegramOutbox(chat_id=1, text="ждёт отправки", created_at=now - timedelta(days=40)),
            TelegramOutbox(chat_id=1, text="давно провалено", failed=True, created_at=now - timedelta(days=40)),
        ])
        db.commit()
        audit_before = db.query(AuditEvent).count()
        result = purge.housekeeping(db)
        assert result == {"rate_events": 1, "password_resets": 0, "outbox": 2}
        assert db.query(AuditEvent).count() == audit_before >= 1
        assert {r.text for r in db.query(TelegramOutbox)} == {"недавно отправлено", "ждёт отправки"}
        keys = {r.key for r in db.query(RateEvent)}
        assert "1.1.1.1" not in keys and "2.2.2.2" in keys  # старая запись удалена, свежая осталась
        assert db.query(PasswordReset).count() == 0
