from datetime import date, timedelta

from tests.helpers import add_colleague, login, register

TODAY = date.today().isoformat()


def _setup(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]
    worker = client.post("/workers", json={"name": "Пётр Иванов", "position": "Плотник", "hourly_rate": 400}).json()["id"]
    return project, worker


def _hours(client, worker, project, hours, day=TODAY, **extra):
    return client.put("/timesheet", json={"worker_id": worker, "project_id": project, "work_date": day, "hours": hours, **extra})


def test_hours_are_saved_and_listed(client):
    project, worker = _setup(client)
    assert _hours(client, worker, project, 8).status_code == 200
    rows = client.get("/timesheet", params={"date_from": TODAY, "date_to": TODAY}).json()
    assert len(rows) == 1 and rows[0]["hours"] == 8 and rows[0]["worker_id"] == worker


def test_setting_hours_again_replaces_and_zero_removes(client):
    project, worker = _setup(client)
    _hours(client, worker, project, 8)
    _hours(client, worker, project, 6)
    rows = client.get("/timesheet", params={"date_from": TODAY, "date_to": TODAY}).json()
    assert [r["hours"] for r in rows] == [6]
    _hours(client, worker, project, 0)
    assert client.get("/timesheet", params={"date_from": TODAY, "date_to": TODAY}).json() == []


def test_one_person_cannot_work_more_than_24_hours_a_day(client):
    project, worker = _setup(client)
    second = client.post("/projects", json={"name": "Баня"}).json()["id"]
    assert _hours(client, worker, project, 14).status_code == 200
    response = _hours(client, worker, second, 12)
    assert response.status_code == 422 and response.json()["detail"] == "day_over_24"
    assert _hours(client, worker, second, 10).status_code == 200  # ровно 24 можно


def test_future_dates_and_bad_hours_are_refused(client):
    project, worker = _setup(client)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert _hours(client, worker, project, 8, day=tomorrow).json()["detail"] == "future_date"
    assert _hours(client, worker, project, 25).status_code == 422
    assert _hours(client, worker, project, -1).status_code == 422


def test_monthly_summary_counts_pay_by_person_and_by_object(client):
    project, worker = _setup(client)
    bath = client.post("/projects", json={"name": "Баня"}).json()["id"]
    helper = client.post("/workers", json={"name": "Олег Сидоров", "hourly_rate": 300}).json()["id"]
    month_start = date.today().replace(day=1)
    day1 = month_start.isoformat()
    day2 = (month_start + timedelta(days=1)).isoformat() if month_start + timedelta(days=1) <= date.today() else day1
    _hours(client, worker, project, 8, day=day1)
    _hours(client, worker, bath, 4, day=day1 if day2 == day1 else day2)
    _hours(client, helper, project, 10, day=day1)
    data = client.get("/timesheet/summary", params={"month": month_start.strftime("%Y-%m")}).json()
    by_name = {w["name"]: w for w in data["workers"]}
    assert by_name["Пётр Иванов"]["hours"] == 12 and by_name["Пётр Иванов"]["pay"] == 4800
    assert by_name["Олег Сидоров"]["pay"] == 3000
    assert data["total_hours"] == 22 and data["total_pay"] == 7800
    objects = {o["name"]: o for o in data["projects"]}
    assert objects["Дом на Лесной"]["hours"] == 18 and objects["Дом на Лесной"]["pay"] == 3200 + 3000
    assert objects["Баня"]["pay"] == 1600


def test_changing_rate_does_not_rewrite_past_days(client):
    project, worker = _setup(client)
    _hours(client, worker, project, 10)
    client.patch(f"/workers/{worker}", json={"hourly_rate": 1000})
    data = client.get("/timesheet/summary", params={"month": date.today().strftime("%Y-%m")}).json()
    assert data["total_pay"] == 4000  # день отработан по 400, а не по новой ставке
    other = client.post("/projects", json={"name": "Забор"}).json()["id"]
    yesterday = date.today() - timedelta(days=1)
    if yesterday.month == date.today().month:
        _hours(client, worker, other, 1, day=yesterday.isoformat())
        again = client.get("/timesheet/summary", params={"month": date.today().strftime("%Y-%m")}).json()
        assert again["total_pay"] == 5000


def test_rate_change_is_written_to_the_audit_log(client):
    _, worker = _setup(client)
    client.patch(f"/workers/{worker}", json={"hourly_rate": 450})
    events = client.get("/audit").json()
    text = " ".join(e["summary"] for e in (events["items"] if isinstance(events, dict) else events))
    assert "ставка в час" in text


def test_hours_entry_is_in_the_audit_log(client):
    project, worker = _setup(client)
    _hours(client, worker, project, 8)
    events = client.get("/audit", params={"entity": "timesheet"}).json()
    items = events["items"] if isinstance(events, dict) else events
    assert items and "Пётр Иванов" in items[0]["summary"] and "8" in items[0]["summary"]


def test_foreman_marks_hours_but_never_sees_rates_or_pay(client, session_factory):
    project, worker = _setup(client)
    add_colleague(session_factory, role="foreman")
    client.post("/auth/logout")
    login(client, "b@x.ru")
    listed = client.get("/workers").json()
    assert listed[0]["name"] == "Пётр Иванов" and listed[0]["hourly_rate"] is None
    assert _hours(client, worker, project, 8).status_code == 200
    assert client.get("/timesheet/summary", params={"month": TODAY[:7]}).status_code == 403
    assert client.post("/workers", json={"name": "Новый"}).status_code == 403
    assert client.patch(f"/workers/{worker}", json={"hourly_rate": 1}).status_code == 403


def test_accountant_sees_pay_but_cannot_mark_hours(client, session_factory):
    project, worker = _setup(client)
    _hours(client, worker, project, 8)
    add_colleague(session_factory, email="acc@x.ru", role="accountant")
    client.post("/auth/logout")
    login(client, "acc@x.ru")
    assert client.get("/workers").json()[0]["hourly_rate"] == 400
    assert client.get("/timesheet/summary", params={"month": TODAY[:7]}).json()["total_pay"] == 3200
    assert _hours(client, worker, project, 5).status_code == 403


def test_other_organization_cannot_touch_workers_or_objects(client):
    project, worker = _setup(client)
    client.post("/auth/logout")
    register(client, email="z@x.ru", org_name="Чужая")
    assert client.get("/workers").json() == []
    assert _hours(client, worker, project, 8).status_code == 404
    assert client.patch(f"/workers/{worker}", json={"name": "Взлом"}).status_code == 404


def test_deactivated_worker_stays_in_history(client):
    project, worker = _setup(client)
    _hours(client, worker, project, 8)
    client.patch(f"/workers/{worker}", json={"active": False})
    assert client.get("/workers").json()[0]["active"] is False
    data = client.get("/timesheet/summary", params={"month": TODAY[:7]}).json()
    assert data["workers"][0]["name"] == "Пётр Иванов"
