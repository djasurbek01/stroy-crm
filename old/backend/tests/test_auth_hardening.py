import re
from datetime import timedelta

import pytest

from app import config, mailer
from app.sec_models import AuditEvent, PasswordReset
from tests.helpers import add_colleague, login, register, upload_document


def bad_login(client, email="a@x.ru", password="wrong-password1"):
    return client.post("/auth/login", json={"email": email, "password": password})


# --- перебор паролей ---

def test_account_locked_after_five_failures_even_with_right_password(client, make_client):
    register(client)
    other = make_client()
    for _ in range(5):
        assert bad_login(other).status_code == 401
    blocked = bad_login(other)
    assert blocked.status_code == 429 and blocked.json()["detail"] == "too_many_attempts"
    assert blocked.headers["retry-after"] == "900"
    right = other.post("/auth/login", json={"email": "a@x.ru", "password": "secret123"})
    assert right.status_code == 429  # верный пароль в блокировку не пускает


def test_successful_login_resets_the_counter(client, make_client):
    register(client)
    other = make_client()
    for _ in range(4):
        bad_login(other)
    assert other.post("/auth/login", json={"email": "a@x.ru", "password": "secret123"}).status_code == 200
    for _ in range(4):
        assert bad_login(other).status_code == 401  # счёт начался заново


def test_unknown_email_is_throttled_too_without_revealing_it(make_client):
    other = make_client()
    for _ in range(5):
        assert bad_login(other, "nobody@x.ru").status_code == 401
    assert bad_login(other, "nobody@x.ru").status_code == 429


def test_failed_logins_are_in_the_audit_log(client, make_client, session_factory):
    register(client)
    bad_login(make_client())
    with session_factory() as db:
        events = db.query(AuditEvent).filter(AuditEvent.action == "login_failed").all()
    assert len(events) == 1 and events[0].summary == "Неудачная попытка входа"


def test_registration_is_rate_limited_per_ip(make_client):
    for i in range(10):
        assert register(make_client(), email=f"u{i}@x.ru", org_name=f"О{i}").status_code == 201
    assert register(make_client(), email="u99@x.ru", org_name="Лишняя").status_code == 429


# --- пароли ---

@pytest.mark.parametrize("password", ["short1", "onlyletters", "12345678", "a@x.ru"])
def test_weak_passwords_rejected_on_register(client, password):
    assert register(client, password=password).status_code == 422


def test_weak_password_error_names_the_reason(client):
    assert register(client, password="onlyletters").json()["detail"] == "weak_password"


def test_change_password_logs_out_other_devices(client, make_client):
    register(client)
    phone = make_client()
    assert phone.post("/auth/login", json={"email": "a@x.ru", "password": "secret123"}).status_code == 200

    changed = client.post("/auth/password", json={"old_password": "secret123", "new_password": "newpass456"})
    assert changed.status_code == 204
    assert client.get("/auth/me").status_code == 200  # текущее устройство осталось
    assert phone.get("/auth/me").status_code == 401  # телефон вышел
    assert make_client().post("/auth/login", json={"email": "a@x.ru", "password": "secret123"}).status_code == 401
    assert make_client().post("/auth/login", json={"email": "a@x.ru", "password": "newpass456"}).status_code == 200


def test_change_password_needs_old_password_and_strong_new_one(client):
    register(client)
    assert client.post("/auth/password", json={"old_password": "nope-nope1", "new_password": "newpass456"}).status_code == 403
    assert client.post("/auth/password", json={"old_password": "secret123", "new_password": "weakweak"}).status_code == 422
    assert client.post("/auth/password", json={"old_password": "secret123", "new_password": "x"}).status_code == 422


def test_change_password_attempts_are_limited(client):
    register(client)
    for _ in range(5):
        client.post("/auth/password", json={"old_password": "nope-nope1", "new_password": "newpass456"})
    assert client.post("/auth/password", json={"old_password": "secret123", "new_password": "newpass456"}).status_code == 429


def test_logout_all_closes_other_sessions_only(client, make_client):
    register(client)
    phone = make_client()
    phone.post("/auth/login", json={"email": "a@x.ru", "password": "secret123"})
    assert client.post("/auth/logout-all").status_code == 204
    assert client.get("/auth/me").status_code == 200
    assert phone.get("/auth/me").status_code == 401


def test_owner_can_reset_member_password_but_not_foreign_or_own(client, make_client, session_factory):
    register(client)
    member_id = add_colleague(session_factory)
    member = make_client()
    login(member, "b@x.ru")

    assert client.post(f"/team/{member_id}/password", json={"password": "freshpass77"}).status_code == 204
    assert member.get("/auth/me").status_code == 401
    assert make_client().post("/auth/login", json={"email": "b@x.ru", "password": "freshpass77"}).status_code == 200

    me_id = client.get("/auth/me").json()["id"]
    assert client.post(f"/team/{me_id}/password", json={"password": "freshpass77"}).status_code == 409
    assert client.post(f"/team/{member_id}/password", json={"password": "weakweak"}).status_code == 422

    stranger = make_client()
    register(stranger, email="z@x.ru", org_name="Чужая")
    assert stranger.post(f"/team/{member_id}/password", json={"password": "freshpass77"}).status_code == 404
    member2 = make_client()
    login(member2, "b@x.ru", password="freshpass77")
    assert member2.post(f"/team/{me_id}/password", json={"password": "freshpass77"}).status_code == 403


# --- сброс пароля по почте ---

@pytest.fixture()
def mailbox(monkeypatch):
    sent = []
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(config, "SMTP_FROM", "crm@test")
    monkeypatch.setattr(config, "BASE_URL", "https://crm.test")
    monkeypatch.setattr(mailer, "sender", lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


def token_from(mail):
    return re.search(r"/#/reset/([\w-]+)", mail[2]).group(1)


def test_reset_flow_end_to_end(client, make_client, mailbox):
    register(client)
    other = make_client()
    assert other.get("/auth/config").json() == {"email_reset": True}
    assert other.post("/auth/forgot", json={"email": "a@x.ru"}).status_code == 202
    assert len(mailbox) == 1 and mailbox[0][0] == "a@x.ru"
    token = token_from(mailbox[0])

    assert other.post("/auth/reset", json={"token": token, "password": "brandnew88"}).status_code == 204
    assert other.get("/auth/me").status_code == 200  # после сброса вход выполнен
    assert client.get("/auth/me").status_code == 401  # старые сессии закрыты
    assert make_client().post("/auth/login", json={"email": "a@x.ru", "password": "brandnew88"}).status_code == 200
    assert other.post("/auth/reset", json={"token": token, "password": "another999"}).status_code == 400  # одноразовая


def test_reset_gives_same_answer_for_unknown_email_and_sends_nothing(client, mailbox):
    register(client)
    known = client.post("/auth/forgot", json={"email": "a@x.ru"})
    unknown = client.post("/auth/forgot", json={"email": "ghost@x.ru"})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    assert [m[0] for m in mailbox] == ["a@x.ru"]


def test_reset_token_rules(client, mailbox, session_factory):
    register(client)
    client.post("/auth/forgot", json={"email": "a@x.ru"})
    token = token_from(mailbox[0])
    assert client.post("/auth/reset", json={"token": "x" * 30, "password": "brandnew88"}).status_code == 400
    assert client.post("/auth/reset", json={"token": token, "password": "weakweak"}).status_code == 422

    with session_factory() as db:
        row = db.query(PasswordReset).one()
        row.expires_at = row.expires_at - timedelta(hours=2)
        db.commit()
    assert client.post("/auth/reset", json={"token": token, "password": "brandnew88"}).status_code == 400


def test_reset_requests_are_limited_per_email(client, mailbox):
    register(client)
    for _ in range(6):
        client.post("/auth/forgot", json={"email": "a@x.ru"})
    assert len(mailbox) == 3


def test_reset_disabled_without_mail(client):
    register(client)
    assert client.get("/auth/config").json() == {"email_reset": False}
    assert client.post("/auth/forgot", json={"email": "a@x.ru"}).status_code == 202


def test_reset_token_is_stored_hashed(client, mailbox, session_factory):
    register(client)
    client.post("/auth/forgot", json={"email": "a@x.ru"})
    token = token_from(mailbox[0])
    with session_factory() as db:
        assert db.query(PasswordReset).one().token_hash != token


# --- заголовки и источник запроса ---

def test_security_headers_on_app_and_api(client):
    for path in ("/", "/health", "/auth/config"):
        r = client.get(path)
        assert r.headers["x-content-type-options"] == "nosniff"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY"
        assert "script-src 'self'" in r.headers["content-security-policy"]
    register(client)
    assert client.get("/auth/me").headers["cache-control"] == "no-store"


def test_cross_site_write_is_refused(client):
    register(client)
    evil = client.post("/projects", json={"name": "X"}, headers={"origin": "https://evil.example"})
    assert evil.status_code == 403 and evil.json()["detail"] == "bad_origin"
    same = client.post("/projects", json={"name": "X"}, headers={"origin": "http://testserver"})
    assert same.status_code == 201
    assert client.post("/projects", json={"name": "Y"}).status_code == 201  # без Origin (curl, тесты) проходит


def test_uploaded_files_are_always_downloaded_not_displayed(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    doc = upload_document(client, project, filename="a.txt", content=b"<script>alert(1)</script>").json()
    r = client.get(f"/documents/{doc['id']}/download")
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert upload_document(client, project, filename="x.html").status_code == 422
    assert upload_document(client, project, filename="x.svg").status_code == 422
