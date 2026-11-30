from datetime import date, datetime, timedelta, timezone

import pytest

from app import config, reminders, telegram, telegram_poll
from app.models import User
from app.sec_models import TelegramOutbox
from tests.helpers import add_colleague, login, register, upload_document
from tests.test_payments import out_doc, statement, upload


@pytest.fixture()
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(config, "TG_TOKEN", "test-token")
    monkeypatch.setattr(config, "TG_BOT", "stroy_test_bot")
    monkeypatch.setattr(telegram, "sender", lambda chat, text: messages.append((chat, text)) or True)
    return messages


@pytest.fixture()
def deliver(session_factory):
    """Запускает то, что в боевой работе делает фоновый процесс: отправляет очередь."""

    def run(**kwargs):
        with session_factory() as db:
            return telegram.flush_outbox(db, **kwargs)

    return run


def set_chat(session_factory, email, chat_id):
    with session_factory() as db:
        db.query(User).filter(User.email == email).one().telegram_chat_id = chat_id
        db.commit()


def queue_rows(session_factory):
    with session_factory() as db:
        return db.query(TelegramOutbox).order_by(TelegramOutbox.id).all()


def test_status_and_link_disabled_without_token(client):
    register(client)
    assert client.get("/telegram/status").json() == {"enabled": False, "linked": False}
    response = client.post("/telegram/link")
    assert response.status_code == 503 and response.json()["detail"] == "telegram_not_configured"


def test_link_flow_via_start_command(client, session_factory, sent, deliver):
    register(client)
    link = client.post("/telegram/link").json()["link"]
    assert link.startswith("https://t.me/stroy_test_bot?start=")
    code = link.split("start=")[1]

    with session_factory() as db:
        telegram_poll.handle_update(db, {"message": {"text": f"/start {code}", "chat": {"id": 555}}})
    deliver()
    assert client.get("/telegram/status").json()["linked"] is True
    assert sent[-1][0] == 555 and "Готово" in sent[-1][1]

    with session_factory() as db:  # код одноразовый
        telegram_poll.handle_update(db, {"message": {"text": f"/start {code}", "chat": {"id": 777}}})
    deliver()
    assert "Не получилось" in sent[-1][1]
    assert client.get("/telegram/status").json()["linked"] is True

    assert client.delete("/telegram/link").status_code == 204
    assert client.get("/telegram/status").json()["linked"] is False


def test_other_messages_are_ignored(session_factory, sent, deliver):
    with session_factory() as db:
        telegram_poll.handle_update(db, {"message": {"text": "привет", "chat": {"id": 1}}})
        telegram_poll.handle_update(db, {})
    deliver()
    assert sent == []


def test_assignee_gets_message_on_submit_and_creator_on_decision(client, session_factory, make_client, sent, deliver):
    register(client)
    foreman = add_colleague(session_factory, role="foreman")
    set_chat(session_factory, "a@x.ru", 100)
    set_chat(session_factory, "b@x.ru", 200)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    doc = upload_document(client, project, title="Акт работ", doc_type="act", assignee_id=foreman, due_date="2026-12-01").json()

    client.post(f"/documents/{doc['id']}/submit")
    assert sent == []  # запрос ничего не отправил сам: только поставил в очередь
    assert len(queue_rows(session_factory)) == 1
    deliver()
    assert sent == [(200, "На согласование: «Акт работ» (Дом, срок 01.12.2026)")]

    assignee = make_client()
    login(assignee, "b@x.ru")
    assignee.post(f"/documents/{doc['id']}/decision", json={"decision": "rejected", "comment": "Нет печати"})
    deliver()
    assert sent[-1] == (100, "Документ «Акт работ» отклонён. Нет печати")


def test_no_message_to_self_or_unlinked_or_without_token(client, session_factory, monkeypatch, deliver):
    register(client)
    me = client.get("/auth/me").json()["id"]
    set_chat(session_factory, "a@x.ru", 100)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    doc = upload_document(client, project, assignee_id=me).json()

    client.post(f"/documents/{doc['id']}/submit")  # токена нет: очередь пуста
    assert queue_rows(session_factory) == []

    monkeypatch.setattr(config, "TG_TOKEN", "t")
    doc2 = upload_document(client, project, assignee_id=me).json()
    client.post(f"/documents/{doc2['id']}/submit")  # исполнитель это сам автор: себе не шлём
    assert queue_rows(session_factory) == []


def test_payment_matched_to_invoice_notifies_owner(client, session_factory, sent, deliver):
    register(client)
    set_chat(session_factory, "a@x.ru", 100)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    party = client.post("/counterparties", json={"name": "ООО Кирпич", "inn": "6600000001"}).json()["id"]
    upload_document(client, project, title="Счёт на бетон", doc_type="invoice", number="147", amount="212000", counterparty_id=party)
    upload(client, statement(out_doc("212000", purpose="по счёту № 147")))
    deliver()
    assert sent == [(100, "Оплачено по счёту №147 «Счёт на бетон»: 212 000.00 ₽")]


# --- очередь: повторы и отказ ---

def test_failed_delivery_is_retried_with_backoff_and_then_given_up(session_factory):
    with session_factory() as db:
        telegram.enqueue(db, 100, "важное")
        db.commit()
    calls = []
    telegram.sender = lambda chat, text: calls.append(chat) or False
    try:
        start = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=1)
        with session_factory() as db:
            assert telegram.flush_outbox(db, now=start) == {"sent": 0, "retry": 1, "failed": 0}
        with session_factory() as db:  # раньше срока повтор не делается
            assert telegram.flush_outbox(db, now=start + timedelta(seconds=30)) == {"sent": 0, "retry": 0, "failed": 0}
        waits = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2)]
        moment = start
        outcomes = []
        for wait in waits:
            moment += wait
            with session_factory() as db:
                outcomes.append(telegram.flush_outbox(db, now=moment))
        assert outcomes[:-1] == [{"sent": 0, "retry": 1, "failed": 0}] * 3
        assert outcomes[-1] == {"sent": 0, "retry": 0, "failed": 1}
        assert len(calls) == 5
        row = queue_rows(session_factory)[0]
        assert row.failed is True and row.sent_at is None and row.attempts == 5
        with session_factory() as db:
            assert telegram.flush_outbox(db, now=moment + timedelta(days=1)) == {"sent": 0, "retry": 0, "failed": 0}
    finally:
        telegram.sender = telegram.send_message


def test_delivery_that_recovers_is_sent_exactly_once(session_factory):
    with session_factory() as db:
        telegram.enqueue(db, 100, "ещё раз")
        db.commit()
    results = iter([False, True])  # первая отправка неудачна, вторая удалась
    delivered = []

    def flaky(chat, text):
        ok = next(results)
        if ok:
            delivered.append(text)
        return ok

    telegram.sender = flaky
    try:
        start = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=1)
        with session_factory() as db:
            telegram.flush_outbox(db, now=start)
        with session_factory() as db:
            telegram.flush_outbox(db, now=start + timedelta(minutes=2))
        with session_factory() as db:
            telegram.flush_outbox(db, now=start + timedelta(hours=1))
        assert delivered == ["ещё раз"]
    finally:
        telegram.sender = telegram.send_message


def test_one_broken_chat_does_not_block_the_others(session_factory):
    with session_factory() as db:
        telegram.enqueue(db, 1, "плохой чат")
        telegram.enqueue(db, 2, "хороший чат")
        db.commit()
    seen = []
    telegram.sender = lambda chat, text: seen.append(chat) or chat == 2
    try:
        with session_factory() as db:
            assert telegram.flush_outbox(db) == {"sent": 1, "retry": 1, "failed": 0}
        assert seen == [1, 2]
    finally:
        telegram.sender = telegram.send_message


def test_send_message_never_raises_or_leaks_the_token(monkeypatch, caplog):
    monkeypatch.setattr(config, "TG_TOKEN", "SECRET-TOKEN-123")

    def boom(*args, **kwargs):
        raise OSError("https://api.telegram.org/botSECRET-TOKEN-123/sendMessage unreachable")

    monkeypatch.setattr(telegram, "api_call", boom)
    with caplog.at_level("WARNING"):
        assert telegram.send_message(1, "x") is False
    assert "SECRET-TOKEN-123" not in caplog.text


def test_queue_survives_while_the_sender_process_is_down(client, session_factory, sent):
    register(client)
    set_chat(session_factory, "a@x.ru", 100)
    other = add_colleague(session_factory)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    doc = upload_document(client, project, assignee_id=other).json()
    set_chat(session_factory, "b@x.ru", 5)
    assert client.post(f"/documents/{doc['id']}/submit").status_code == 200
    assert len(queue_rows(session_factory)) == 1 and sent == []  # сообщение ждёт отправителя в таблице


def test_daily_digest(client, session_factory, sent, deliver):
    register(client)
    other = add_colleague(session_factory)
    set_chat(session_factory, "b@x.ru", 200)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    today = date.today()
    upload_document(client, project, title="Просрочен", assignee_id=other, due_date=(today - timedelta(days=3)).isoformat())
    upload_document(client, project, title="Завтра", assignee_id=other, due_date=(today + timedelta(days=1)).isoformat())
    upload_document(client, project, title="Через неделю", assignee_id=other, due_date=(today + timedelta(days=7)).isoformat())
    upload_document(client, project, title="Без срока", assignee_id=other)

    with session_factory() as db:
        digest = reminders.build_digest(db, today)
    assert list(digest) == [other]
    text = digest[other]
    assert "• Просрочен" in text and "• Завтра" in text
    assert "Через неделю" not in text and "Без срока" not in text
