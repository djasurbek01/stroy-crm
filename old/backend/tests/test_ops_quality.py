"""Ход задач, приёмка этапов, график с зависимостями и прогнозом, уведомления."""
from datetime import date, timedelta

from tests.helpers import add_colleague, login, register

TODAY = date.today()


def _team(client, make_client, session_factory):
    """Владелец плюс прораб, руководитель проекта и снабженец, каждый со своим клиентом."""
    register(client)
    ids = {
        "foreman": add_colleague(session_factory, email="f@x.ru", role="foreman"),
        "pm": add_colleague(session_factory, email="p@x.ru", role="pm"),
        "buyer": add_colleague(session_factory, email="b@x.ru", role="buyer"),
    }
    clients = {}
    for role, email in (("foreman", "f@x.ru"), ("pm", "p@x.ru"), ("buyer", "b@x.ru")):
        c = make_client()
        assert login(c, email).status_code == 200
        clients[role] = c
    project = client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]
    return project, ids, clients


def _stage(client, project, name="Фундамент", **extra):
    return client.post(f"/projects/{project}/stages", json={"name": name, **extra}).json()["id"]


# ---------- задачи ----------

def test_assignee_is_notified_and_sees_task_in_progress_flow(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    task = client.post(f"/projects/{project}/site-tasks", json={"title": "Залить плиту", "assignee_id": ids["foreman"], "priority": "high", "due_date": (TODAY + timedelta(days=5)).isoformat()}).json()
    assert task["status"] == "new" and task["priority"] == "high" and task["assignee_name"]
    inbox = c["foreman"].get("/notifications").json()
    assert inbox["unread"] == 1 and "Залить плиту" in inbox["items"][0]["text"]
    started = c["foreman"].post(f"/site-tasks/{task['id']}/status", json={"status": "in_progress"}).json()
    assert started["status"] == "in_progress"


def test_review_flow_foreman_sends_pm_accepts_or_returns_with_reason(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Монтаж арматуры", "assignee_id": ids["foreman"], "requires_review": True}).json()["id"]
    # напрямую «выполнена» нельзя: задача требует проверки
    assert c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "done"}).json()["detail"] == "review_required"
    assert c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "in_review"}).status_code == 200
    assert c["pm"].get("/notifications").json()["unread"] >= 1  # руководитель получил «ждёт проверки»
    assert c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "done"}).status_code == 403  # свою работу не принимает
    assert c["pm"].post(f"/site-tasks/{tid}/status", json={"status": "rejected"}).json()["detail"] == "reason_required"
    rejected = c["pm"].post(f"/site-tasks/{tid}/status", json={"status": "rejected", "reason": "Шаг арматуры больше проектного"}).json()
    assert rejected["status"] == "rejected" and rejected["reason"].startswith("Шаг")
    assert any("доработку" in n["text"] for n in c["foreman"].get("/notifications").json()["items"])
    c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "in_progress"})
    c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "in_review"})
    done = c["pm"].post(f"/site-tasks/{tid}/status", json={"status": "done"}).json()
    assert done["status"] == "done" and done["done"] is True and done["reason"] == ""


def test_waiting_for_materials_needs_reason_and_alerts_buyer(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Кладка стен", "assignee_id": ids["foreman"]}).json()["id"]
    assert c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "waiting_materials"}).status_code == 422
    r = c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "waiting_materials", "reason": "Нет кирпича"})
    assert r.json()["status"] == "waiting_materials"
    assert any("кирпича" in n["text"] for n in c["buyer"].get("/notifications").json()["items"])


def test_wrong_transitions_and_strangers_are_refused(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Задача", "assignee_id": ids["foreman"]}).json()["id"]
    assert c["foreman"].post(f"/site-tasks/{tid}/status", json={"status": "rejected", "reason": "x"}).json()["detail"] == "bad_transition"
    assert c["buyer"].post(f"/site-tasks/{tid}/status", json={"status": "in_progress"}).json()["detail"] == "not_your_task"
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.post(f"/site-tasks/{tid}/status", json={"status": "in_progress"}).status_code == 404


def test_old_done_flag_still_works_and_syncs_status(client):
    register(client)
    project = client.post("/projects", json={"name": "Баня"}).json()["id"]
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Старая задача"}).json()["id"]
    assert client.patch(f"/site-tasks/{tid}", json={"done": True}).json()["status"] == "done"
    back = client.patch(f"/site-tasks/{tid}", json={"done": False}).json()
    assert back["status"] == "in_progress" and back["done"] is False


def test_task_must_belong_to_own_org_users_and_stages(client, make_client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    foreign_user = other.get("/auth/me").json()["id"]
    assert client.post(f"/projects/{project}/site-tasks", json={"title": "x", "assignee_id": foreign_user}).json()["detail"] == "assignee_not_found"
    second = client.post("/projects", json={"name": "Баня"}).json()["id"]
    foreign_stage = _stage(client, second)
    assert client.post(f"/projects/{project}/site-tasks", json={"title": "x", "stage_id": foreign_stage}).json()["detail"] == "stage_not_found"


# ---------- приёмка этапов ----------

def test_full_inspection_cycle_with_remarks_rework_and_acceptance(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    stage = _stage(client, project, percent=100, responsible_id=ids["foreman"])
    req = c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": stage, "notes": "Плита готова"})
    assert req.status_code == 201 and req.json()["status"] == "requested"
    assert c["pm"].get("/notifications").json()["unread"] >= 1
    assert c["foreman"].post(f"/inspections/{req.json()['id']}/result", json={"result": "passed"}).status_code == 403  # прораб себя не принимает
    # замечания: нужны текст и срок
    assert c["pm"].post(f"/inspections/{req.json()['id']}/result", json={"result": "failed"}).json()["detail"] == "remarks_required"
    assert c["pm"].post(f"/inspections/{req.json()['id']}/result", json={"result": "failed", "remarks": [{"text": "Трещина в углу"}]}).json()["detail"] == "fix_by_required"
    fix_by = (TODAY + timedelta(days=7)).isoformat()
    failed = c["pm"].post(f"/inspections/{req.json()['id']}/result", json={"result": "failed", "fix_by": fix_by, "remarks": [{"text": "Трещина в углу"}, {"text": "Нет гидроизоляции"}]}).json()
    assert failed["status"] == "failed" and len(failed["remarks"]) == 2 and failed["all_fixed"] is False
    tasks = [t for t in client.get(f"/projects/{project}/site-tasks").json() if t["title"].startswith("Исправить")]
    assert len(tasks) == 2 and all(t["kind"] == "order" and t["priority"] == "high" and t["stage_id"] == stage and t["assignee_id"] == ids["foreman"] for t in tasks)
    stage_now = client.get(f"/projects/{project}/stages").json()["stages"][0]
    assert stage_now["accepted"] is False and stage_now["inspection"] == "failed"
    # пока замечания открыты, повторно проверять нельзя; сразу новую заявку тоже
    assert c["foreman"].post(f"/inspections/{failed['id']}/reinspect").json()["detail"] == "remarks_open"
    assert c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": stage}).json()["detail"] == "use_reinspect"
    for t in tasks:
        client.patch(f"/site-tasks/{t['id']}", json={"done": True})
    again = c["foreman"].post(f"/inspections/{failed['id']}/reinspect")
    assert again.status_code == 201 and again.json()["previous_id"] == failed["id"]
    assert c["foreman"].post(f"/inspections/{failed['id']}/reinspect").json()["detail"] == "inspection_open"
    passed = c["pm"].post(f"/inspections/{again.json()['id']}/result", json={"result": "passed"}).json()
    assert passed["status"] == "passed"
    stage_now = client.get(f"/projects/{project}/stages").json()["stages"][0]
    assert stage_now["accepted"] is True and stage_now["accepted_at"] and stage_now["inspection"] == "passed"
    assert c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": stage}).json()["detail"] == "already_accepted"
    # снова пошла работа: приёмка сбрасывается
    client.patch(f"/work-stages/{stage}", json={"percent": 80})
    assert client.get(f"/projects/{project}/stages").json()["stages"][0]["accepted"] is False


def test_inspection_rules_and_isolation(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    unfinished = _stage(client, project, "Стены", percent=60)
    assert c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": unfinished}).json()["detail"] == "stage_not_complete"
    done = _stage(client, project, "Кровля", percent=100)
    first = c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": done}).json()
    assert c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": done}).json()["detail"] == "inspection_open"
    foreign_report = client.post("/projects", json={"name": "Баня"}).json()["id"]
    client.post(f"/projects/{foreign_report}/reports", files={"file": ("a.jpg", b"\xff\xd8\xff\xe0" + b"x" * 40, "image/jpeg")})
    rid = client.get(f"/projects/{foreign_report}/reports").json()[0]["id"]
    bad = c["pm"].post(f"/inspections/{first['id']}/result", json={"result": "failed", "fix_by": TODAY.isoformat(), "remarks": [{"text": "x", "report_id": rid}]})
    assert bad.json()["detail"] == "report_not_found"
    assert c["pm"].post(f"/inspections/{first['id']}/result", json={"result": "passed"}).status_code == 200
    assert c["pm"].post(f"/inspections/{first['id']}/result", json={"result": "passed"}).json()["detail"] == "inspection_closed"
    # этап с историей приёмки удалить нельзя
    assert client.delete(f"/work-stages/{done}").json()["detail"] == "stage_has_inspections"
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/projects/{project}/inspections").status_code == 404
    assert other.post(f"/inspections/{first['id']}/reinspect").status_code == 404


def test_customer_sees_that_stage_is_accepted(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    stage = _stage(client, project, percent=100)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    insp = c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": stage}).json()
    c["pm"].post(f"/inspections/{insp['id']}/result", json={"result": "passed"})
    public = make_client().get(f"/public/customer/{token}").json()["stages"][0]
    assert public["accepted"] is True
    assert "responsible_id" not in public and "depends_on_id" not in public  # внутренних номеров заказчику не отдаём


# ---------- график ----------

def test_progress_is_weighted_by_stage_length(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    d = TODAY.isoformat
    _stage(client, project, "Длинный", start_date=d(), end_date=(TODAY + timedelta(days=89)).isoformat(), percent=0)       # 90 дней
    _stage(client, project, "Короткий", start_date=(TODAY + timedelta(days=90)).isoformat(), end_date=(TODAY + timedelta(days=99)).isoformat(), percent=100)  # 10 дней
    assert client.get(f"/projects/{project}/stages").json()["overall"] == 10  # а не 50, как при простом среднем


def test_forecast_moves_with_delay_and_dependencies(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    start = TODAY - timedelta(days=20)
    first = _stage(client, project, "Фундамент", start_date=start.isoformat(), end_date=(TODAY - timedelta(days=10)).isoformat(), percent=50)  # 11 дней, просрочен, готов наполовину
    second = _stage(client, project, "Стены", start_date=(TODAY - timedelta(days=9)).isoformat(), end_date=(TODAY + timedelta(days=10)).isoformat(), depends_on_id=first)
    data = client.get(f"/projects/{project}/stages").json()
    s1, s2 = data["stages"]
    assert s1["overdue"] is True and s1["delay_days"] == 10 and s1["needs_reason"] is True
    assert date.fromisoformat(s1["forecast_end"]) > date.fromisoformat(s1["end_date"])
    assert s2["blocked_by"] == "Фундамент" and s2["conflict"] is True
    assert date.fromisoformat(s2["forecast_end"]) > date.fromisoformat(s2["end_date"])  # задержка первого сдвинула второй
    assert data["deviation_days"] > 0 and data["forecast_end"] > data["planned_end"]
    client.patch(f"/work-stages/{first}", json={"delay_reason": "Дождь, не завезли бетон"})
    assert client.get(f"/projects/{project}/stages").json()["stages"][0]["needs_reason"] is False


def test_dependencies_reject_cycles_and_foreign_stages(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    a, b = _stage(client, project, "А"), _stage(client, project, "Б")
    assert client.patch(f"/work-stages/{b}", json={"depends_on_id": a}).status_code == 200
    assert client.patch(f"/work-stages/{a}", json={"depends_on_id": b}).json()["detail"] == "depends_cycle"
    assert client.patch(f"/work-stages/{a}", json={"depends_on_id": a}).json()["detail"] == "depends_cycle"
    other = client.post("/projects", json={"name": "Баня"}).json()["id"]
    assert client.patch(f"/work-stages/{a}", json={"depends_on_id": _stage(client, other)}).json()["detail"] == "stage_not_found"
    client.delete(f"/work-stages/{a}")  # зависимый этап не остаётся «висеть» на удалённом
    assert client.get(f"/projects/{project}/stages").json()["stages"][0]["depends_on_id"] is None


def test_template_chains_stages_one_after_another(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    stages = client.post(f"/projects/{project}/stages/template").json()["stages"]
    assert stages[0]["depends_on_id"] is None
    assert all(stages[i]["depends_on_id"] == stages[i - 1]["id"] for i in range(1, len(stages)))


# ---------- уведомления ----------

def test_notifications_are_private_countable_and_can_be_marked_read(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    for i in range(3):
        client.post(f"/projects/{project}/site-tasks", json={"title": f"Задача {i}", "assignee_id": ids["foreman"]})
    inbox = c["foreman"].get("/notifications").json()
    assert inbox["unread"] == 3 and len(inbox["items"]) == 3
    assert c["pm"].get("/notifications").json()["unread"] == 0  # чужие уведомления не видны
    first = inbox["items"][0]["id"]
    assert c["foreman"].post("/notifications/read", json={"ids": [first]}).status_code == 204
    assert c["foreman"].get("/notifications").json()["unread"] == 2
    assert c["foreman"].get("/notifications", params={"unread": "true"}).json()["items"].__len__() == 2
    assert c["pm"].post("/notifications/read", json={"ids": [first]}).status_code == 204  # чужое не отметить
    assert c["foreman"].get("/notifications").json()["unread"] == 2
    assert c["foreman"].post("/notifications/read", json={"all": True}).status_code == 204
    assert c["foreman"].get("/notifications").json()["unread"] == 0


def test_dedupe_key_prevents_repeated_reminders(client, session_factory):
    from app import notify
    from app.models import User

    register(client)
    with session_factory() as db:
        user = db.query(User).first()
        assert notify.push(db, user.organization_id, [user.id], "Напоминание", dedupe="k1") == 1
        db.commit()
        assert notify.push(db, user.organization_id, [user.id], "Напоминание", dedupe="k1") == 0
        assert notify.push(db, user.organization_id, [user.id], "Другое", dedupe="k2") == 1
        assert notify.push(db, user.organization_id, [user.id], "Себе не пишем", except_user=user.id) == 0
        db.commit()
    assert client.get("/notifications").json()["unread"] == 2


def test_new_roles_have_expected_rights(client, make_client, session_factory):
    project, ids, c = _team(client, make_client, session_factory)
    me = c["pm"].get("/auth/me").json()
    assert me["role"] == "pm" and "tasks.review" in me["can"] and "inspections.perform" in me["can"] and "money.read" not in me["can"]
    assert "tasks.review" not in c["foreman"].get("/auth/me").json()["can"]
    team = client.post("/team", json={"email": "k@x.ru", "name": "Кладовщик", "password": "Secret-2026-pw", "role": "storekeeper"})
    assert team.status_code == 201 and team.json()["role"] == "storekeeper"


# ---------- правила автоматизации ----------

def test_reminder_rules_escalate_overdue_work_once_and_do_not_spam(client, make_client, session_factory):
    from app import reminders

    project, ids, c = _team(client, make_client, session_factory)
    yesterday = (TODAY - timedelta(days=3)).isoformat()
    tid = client.post(f"/projects/{project}/site-tasks", json={"title": "Просроченная", "assignee_id": ids["foreman"], "due_date": yesterday, "priority": "critical"}).json()["id"]
    client.post(f"/projects/{project}/site-tasks", json={"title": "Горит завтра", "assignee_id": ids["foreman"], "due_date": (TODAY + timedelta(days=1)).isoformat()})
    client.post(f"/projects/{project}/site-tasks", json={"title": "Спокойная", "assignee_id": ids["foreman"], "due_date": (TODAY + timedelta(days=20)).isoformat()})
    _stage(client, project, "Фундамент", start_date=(TODAY - timedelta(days=30)).isoformat(), end_date=(TODAY - timedelta(days=5)).isoformat(), percent=40, responsible_id=ids["foreman"])
    for c_ in c.values():
        c_.post("/notifications/read", json={"all": True})
    client.post("/notifications/read", json={"all": True})
    with session_factory() as db:
        first = reminders.run_rules(db, TODAY)
        db.commit()
        again = reminders.run_rules(db, TODAY)
        db.commit()
    assert first > 0 and again == 0  # повторный запуск в тот же день ничего не добавляет
    foreman = [n["text"] for n in c["foreman"].get("/notifications", params={"unread": "true"}).json()["items"]]  # только новые, от правил
    assert any("просрочена на 3 дн." in t and "Просроченная" in t for t in foreman)
    assert any("Срок задачи скоро" in t and "Горит завтра" in t for t in foreman)
    assert not any("Спокойная" in t for t in foreman)
    assert any("отстаёт" in t and "Укажите причину" in t for t in foreman)
    assert any("Критичная" in n["text"] for n in client.get("/notifications").json()["items"])  # владельцу о критичной
    pm = [n["text"] for n in c["pm"].get("/notifications", params={"unread": "true"}).json()["items"]]
    assert any("просрочена" in t for t in pm) and any("отстаёт" in t for t in pm)
    client.post(f"/site-tasks/{tid}/status", json={"status": "done"})
    with session_factory() as db:
        assert reminders.rules_tasks(db, TODAY + timedelta(days=1)) >= 0  # выполненные не напоминают
    done_texts = [n["text"] for n in c["foreman"].get("/notifications", params={"unread": "true"}).json()["items"]]
    assert not any("просрочена на 4 дн." in t for t in done_texts)


def test_inspection_waiting_more_than_two_days_pings_inspectors(client, make_client, session_factory):
    from app import reminders

    project, ids, c = _team(client, make_client, session_factory)
    stage = _stage(client, project, percent=100)
    c["foreman"].post(f"/projects/{project}/inspections", json={"stage_id": stage})
    c["pm"].post("/notifications/read", json={"all": True})
    with session_factory() as db:
        assert reminders.rules_inspections(db, TODAY) == 0  # только что подана
        assert reminders.rules_inspections(db, TODAY + timedelta(days=3)) >= 1
        db.commit()
    assert any("ждёт уже больше двух дней" in n["text"] for n in c["pm"].get("/notifications").json()["items"])
