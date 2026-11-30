from tests.helpers import add_colleague, login, register

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 200
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"v" * 400


def _setup(client):
    register(client)
    project = client.post("/projects", json={"name": "Дом на Лесной"}).json()["id"]
    stage = client.post(f"/projects/{project}/stages", json={"name": "Фундамент"}).json()["id"]
    return project, stage


def _up(client, project, data, name="f.jpg", **form):
    return client.post(f"/projects/{project}/reports", files={"file": (name, data, "application/octet-stream")}, data=form)


def test_photo_and_video_are_uploaded_listed_and_served(client):
    project, stage = _setup(client)
    photo = _up(client, project, JPEG, stage_id=str(stage), caption="Армирование")
    video = _up(client, project, MP4, name="x.mp4", stage_id=str(stage))
    assert photo.status_code == 201 and photo.json()["kind"] == "photo" and video.json()["kind"] == "video"
    rows = client.get(f"/projects/{project}/reports", params={"stage_id": stage}).json()
    assert len(rows) == 2
    served = client.get(photo.json()["url"])
    assert served.status_code == 200 and served.content == JPEG and served.headers["content-type"] == "image/jpeg"


def test_type_is_decided_by_content_not_by_name(client):
    project, _ = _setup(client)
    fake = _up(client, project, b"<html><script>alert(1)</script></html>", name="evil.jpg")
    assert fake.status_code == 422 and fake.json()["detail"] == "report_type_not_allowed"
    assert _up(client, project, PNG, name="really.txt").json()["kind"] == "photo"  # настоящая картинка с кривым именем
    assert _up(client, project, b"").status_code == 422


def test_size_limits_and_storage_cap(client, monkeypatch):
    from app.routers import reports

    project, _ = _setup(client)
    assert _up(client, project, JPEG + b"0" * (reports.MAX_PHOTO_BYTES), name="big.jpg").json()["detail"] == "photo_too_large"
    monkeypatch.setattr(reports, "ORG_LIMIT_BYTES", 300)
    assert _up(client, project, JPEG).status_code == 201
    assert _up(client, project, JPEG).json()["detail"] == "reports_storage_full"


def test_stage_must_belong_to_the_project(client):
    project, _ = _setup(client)
    other = client.post("/projects", json={"name": "Баня"}).json()["id"]
    foreign_stage = client.post(f"/projects/{other}/stages", json={"name": "Кровля"}).json()["id"]
    assert _up(client, project, JPEG, stage_id=str(foreign_stage)).status_code == 404


def test_customer_sees_and_downloads_only_own_project_files(client, make_client):
    project, stage = _setup(client)
    token = client.post(f"/projects/{project}/customer-link").json()["token"]
    mine = _up(client, project, JPEG, stage_id=str(stage)).json()
    other = client.post("/projects", json={"name": "Баня"}).json()["id"]
    theirs = _up(client, other, PNG).json()
    anon = make_client()
    data = anon.get(f"/public/customer/{token}").json()
    assert [r["id"] for r in data["reports"]] == [mine["id"]]
    assert data["reports"][0]["url"] == f"/public/customer/{token}/reports/{mine['id']}/file"
    assert anon.get(data["reports"][0]["url"]).content == JPEG
    assert anon.get(f"/public/customer/{token}/reports/{theirs['id']}/file").status_code == 404
    assert anon.get(f"/reports/{mine['id']}/file").status_code == 401  # внутренний адрес закрыт без входа


def test_delete_removes_file_and_stage_delete_keeps_photos(client, storage_dir):
    project, stage = _setup(client)
    report = _up(client, project, JPEG, stage_id=str(stage)).json()
    assert client.delete(f"/work-stages/{stage}").status_code == 204
    rows = client.get(f"/projects/{project}/reports").json()
    assert len(rows) == 1 and rows[0]["stage_id"] is None
    files_before = [p for p in storage_dir.rglob("*") if p.is_file()]
    assert len(files_before) == 1
    assert client.delete(f"/reports/{report['id']}").status_code == 204
    assert [p for p in storage_dir.rglob("*") if p.is_file()] == []


def test_other_org_and_roles(client, make_client, session_factory):
    project, _ = _setup(client)
    report = _up(client, project, JPEG).json()
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    assert other.get(report["url"]).status_code == 404
    assert other.delete(f"/reports/{report['id']}").status_code == 404
    add_colleague(session_factory, role="accountant")
    acc = make_client()
    login(acc, "b@x.ru")
    assert acc.get(report["url"]).status_code == 200
    assert acc.post(f"/projects/{project}/reports", files={"file": ("f.jpg", JPEG, "image/jpeg")}).status_code == 403
