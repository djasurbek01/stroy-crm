from datetime import date, timedelta

from tests.helpers import add_colleague, login, register


def _project(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Лесной", "address": "Екатеринбург, Лесная 5"}).json()["id"]


def _stage(client, project, name="Фундамент", **extra):
    return client.post(f"/projects/{project}/stages", json={"name": name, **extra})


def test_stage_is_created_edited_and_progress_is_averaged(client):
    project = _project(client)
    a = _stage(client, project, "Фундамент", percent=100).json()["id"]
    _stage(client, project, "Стены")
    data = client.get(f"/projects/{project}/stages").json()
    assert [s["name"] for s in data["stages"]] == ["Фундамент", "Стены"]
    assert data["overall"] == 50
    assert data["stages"][0]["status"] == "done" and data["stages"][1]["status"] == "not_started"
    client.patch(f"/work-stages/{a}", json={"percent": 40})
    assert client.get(f"/projects/{project}/stages").json()["stages"][0]["status"] == "in_progress"


def test_bad_dates_and_percent_are_refused(client):
    project = _project(client)
    r = _stage(client, project, start_date="2026-05-10", end_date="2026-05-01")
    assert r.status_code == 422 and r.json()["detail"] == "dates_order"
    assert _stage(client, project, percent=101).status_code == 422
    assert _stage(client, project, "   ").status_code == 422
    sid = _stage(client, project).json()["id"]
    assert client.patch(f"/work-stages/{sid}", json={"start_date": "2026-05-10", "end_date": "2026-05-01"}).status_code == 422


def test_overdue_flag(client):
    project = _project(client)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    _stage(client, project, "Просрочен", end_date=yesterday, percent=50)
    _stage(client, project, "Готов", end_date=yesterday, percent=100)
    stages = client.get(f"/projects/{project}/stages").json()["stages"]
    assert [s["overdue"] for s in stages] == [True, False]


def test_template_creates_house_schedule_once(client):
    project = _project(client)
    data = client.post(f"/projects/{project}/stages/template").json()
    names = [s["name"] for s in data["stages"]]
    assert names[0] == "Фундамент" and len(names) == 6
    # этапы идут встык: каждый начинается на следующий день после конца предыдущего
    st = data["stages"]
    assert date.fromisoformat(st[1]["start_date"]) == date.fromisoformat(st[0]["end_date"]) + timedelta(days=1)
    assert client.post(f"/projects/{project}/stages/template").status_code == 409


def test_shift_moves_this_and_later_stages_only(client):
    project = _project(client)
    data = client.post(f"/projects/{project}/stages/template").json()["stages"]
    second = data[1]["id"]
    moved = client.post(f"/projects/{project}/stages/{second}/shift", json={"days": 7}).json()["stages"]
    assert moved[0]["start_date"] == data[0]["start_date"]
    for before, after in zip(data[1:], moved[1:]):
        assert date.fromisoformat(after["start_date"]) == date.fromisoformat(before["start_date"]) + timedelta(days=7)
        assert date.fromisoformat(after["end_date"]) == date.fromisoformat(before["end_date"]) + timedelta(days=7)


def test_customer_link_shows_stages_but_no_money_or_internal_data(client, make_client):
    project = _project(client)
    _stage(client, project, "Фундамент", percent=100)
    link = client.post(f"/projects/{project}/customer-link").json()
    assert link["path"].startswith("/customer.html?t=")
    anon = make_client()  # клиент без входа
    data = anon.get(f"/public/customer/{link['token']}").json()
    assert data["project"]["name"] == "Дом на Лесной" and data["overall"] == 100
    assert data["stages"][0]["name"] == "Фундамент"
    assert set(data) == {"company", "project", "stages", "overall", "tasks", "reports", "docs", "activity", "camera", "schedule"}
    assert set(data["company"]) == {"name", "phone", "email"} and set(data["project"]) == {"name", "address"}
    text = str(data).lower()
    for secret in ("amount", "price", "hourly", "customer_token", "organization_id"):
        assert secret not in text


def test_customer_link_can_be_turned_off_and_unknown_is_404(client):
    project = _project(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    assert client.get(f"/public/customer/{token}").status_code == 200
    assert client.delete(f"/projects/{project}/customer-link").status_code == 204
    assert client.get(f"/public/customer/{token}").status_code == 404
    assert client.get("/public/customer/nope").status_code == 404


def test_other_organization_cannot_touch_stages(client, make_client):
    project = _project(client)
    sid = _stage(client, project).json()["id"]
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(f"/projects/{project}/stages").status_code == 404
    assert other.patch(f"/work-stages/{sid}", json={"percent": 5}).status_code == 404
    assert other.delete(f"/work-stages/{sid}").status_code == 404
    assert other.post(f"/projects/{project}/customer-link").status_code == 404


def test_foreman_edits_schedule_but_cannot_share_link(client, make_client, session_factory):
    project = _project(client)
    add_colleague(session_factory, role="foreman")
    foreman = make_client()
    login(foreman, "b@x.ru")
    assert foreman.post(f"/projects/{project}/stages", json={"name": "Кровля"}).status_code == 201
    assert foreman.post(f"/projects/{project}/customer-link").status_code == 403
