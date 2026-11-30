import pytest

from app import config
from tests.helpers import add_colleague, login, register, upload_document


@pytest.fixture()
def project_id(client):
    register(client)
    return client.post("/projects", json={"name": "Дом на Ленина"}).json()["id"]


def test_upload_and_download(client, project_id):
    response = upload_document(client, project_id, content=b"hello pdf")
    assert response.status_code == 201
    doc = response.json()
    assert doc["status"] == "draft"
    assert doc["version"] == 1
    assert doc["doc_type"] == "contract"
    assert doc["overdue"] is False

    download = client.get(f"/documents/{doc['id']}/download")
    assert download.status_code == 200
    assert download.content == b"hello pdf"

    detail = client.get(f"/documents/{doc['id']}").json()
    assert [v["filename"] for v in detail["versions"]] == ["dogovor.pdf"]
    assert detail["approvals"] == []


def test_upload_requires_login(client):
    response = client.post(
        "/projects/1/documents",
        data={"title": "X", "doc_type": "act"},
        files={"file": ("a.pdf", b"x", "application/pdf")},
    )
    assert response.status_code == 401


def test_bad_file_type_rejected(client, project_id):
    response = upload_document(client, project_id, filename="virus.exe")
    assert response.status_code == 422
    assert response.json()["detail"] == "file_type_not_allowed"


def test_empty_file_rejected(client, project_id):
    response = upload_document(client, project_id, content=b"")
    assert response.status_code == 422
    assert response.json()["detail"] == "file_empty"


def test_too_large_file_rejected(client, project_id, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILE_BYTES", 10)
    response = upload_document(client, project_id, content=b"x" * 11)
    assert response.status_code == 413
    assert response.json()["detail"] == "file_too_large"


def test_bad_doc_type_rejected(client, project_id):
    response = upload_document(client, project_id, doc_type="bogus")
    assert response.status_code == 422


def test_unknown_project_404(client):
    register(client)
    assert upload_document(client, 999).status_code == 404


def test_filename_cannot_escape_storage(client, project_id, storage_dir):
    response = upload_document(client, project_id, filename="../../evil.pdf")
    assert response.status_code == 201
    assert not (storage_dir.parent / "evil.pdf").exists()
    detail = client.get(f"/documents/{response.json()['id']}").json()
    assert detail["versions"][0]["filename"] == "evil.pdf"


def test_list_filters_and_search(client, project_id):
    other_project = client.post("/projects", json={"name": "Склад"}).json()["id"]
    upload_document(client, project_id, title="Договор с Кирпичом", doc_type="contract")
    upload_document(client, project_id, title="Счёт на бетон", doc_type="invoice")
    upload_document(client, other_project, title="Акт скрытых работ", doc_type="act")
    upload_document(client, project_id, title="Старый счёт", doc_type="invoice", due_date="2020-01-01")

    def titles(**params):
        return sorted(d["title"] for d in client.get("/documents", params=params).json())

    assert len(titles()) == 4
    assert titles(project_id=other_project) == ["Акт скрытых работ"]
    assert titles(doc_type="invoice") == ["Старый счёт", "Счёт на бетон"]
    assert titles(q="кирпич") == ["Договор с Кирпичом"]
    assert titles(overdue="true") == ["Старый счёт"]
    assert titles(status="signed") == []


def test_counterparty_filter(client, project_id):
    cid = client.post("/counterparties", json={"name": "ООО Кирпич"}).json()["id"]
    upload_document(client, project_id, title="С контрагентом", counterparty_id=cid)
    upload_document(client, project_id, title="Без контрагента")
    found = client.get("/documents", params={"counterparty_id": cid}).json()
    assert [d["title"] for d in found] == ["С контрагентом"]


def test_foreign_counterparty_rejected(client, project_id, make_client):
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")
    foreign_id = other.post("/counterparties", json={"name": "Чужой"}).json()["id"]
    response = upload_document(client, project_id, counterparty_id=foreign_id)
    assert response.status_code == 404


def test_new_version_keeps_old_file(client, project_id):
    doc_id = upload_document(client, project_id, content=b"v1").json()["id"]
    response = client.post(
        f"/documents/{doc_id}/versions",
        files={"file": ("dogovor_v2.pdf", b"v2", "application/pdf")},
    )
    assert response.status_code == 201
    assert response.json()["version"] == 2

    assert client.get(f"/documents/{doc_id}/download").content == b"v2"
    assert client.get(f"/documents/{doc_id}/download", params={"version": 1}).content == b"v1"
    assert client.get(f"/documents/{doc_id}/download", params={"version": 9}).status_code == 404
    detail = client.get(f"/documents/{doc_id}").json()
    assert [v["version"] for v in detail["versions"]] == [1, 2]


def test_approval_flow_approved(client, project_id):
    doc_id = upload_document(client, project_id).json()["id"]
    assert client.post(f"/documents/{doc_id}/decision", json={"decision": "approved"}).status_code == 409

    submitted = client.post(f"/documents/{doc_id}/submit")
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "in_review"
    assert client.post(f"/documents/{doc_id}/submit").status_code == 409

    decided = client.post(
        f"/documents/{doc_id}/decision", json={"decision": "approved", "comment": "Ок"}
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "signed"

    detail = client.get(f"/documents/{doc_id}").json()
    assert detail["approvals"][0]["decision"] == "approved"
    assert detail["approvals"][0]["comment"] == "Ок"

    blocked = client.post(
        f"/documents/{doc_id}/versions", files={"file": ("n.pdf", b"n", "application/pdf")}
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "document_signed"


def test_rejected_then_new_version_returns_to_draft(client, project_id):
    doc_id = upload_document(client, project_id).json()["id"]
    client.post(f"/documents/{doc_id}/submit")
    rejected = client.post(
        f"/documents/{doc_id}/decision", json={"decision": "rejected", "comment": "Нет печати"}
    )
    assert rejected.json()["status"] == "rejected"

    again = client.post(
        f"/documents/{doc_id}/versions", files={"file": ("fix.pdf", b"fix", "application/pdf")}
    )
    assert again.status_code == 201
    assert client.get(f"/documents/{doc_id}").json()["status"] == "draft"


def test_only_assignee_or_owner_can_decide(client, session_factory, make_client, project_id):
    colleague_id = add_colleague(session_factory, role="foreman")
    third_id = add_colleague(session_factory, email="c@x.ru", role="buyer")

    doc_id = upload_document(client, project_id, assignee_id=colleague_id).json()["id"]
    client.post(f"/documents/{doc_id}/submit")

    stranger = make_client()
    login(stranger, "c@x.ru")
    forbidden = stranger.post(f"/documents/{doc_id}/decision", json={"decision": "approved"})
    assert forbidden.status_code == 403

    assignee = make_client()
    login(assignee, "b@x.ru")
    ok = assignee.post(f"/documents/{doc_id}/decision", json={"decision": "approved"})
    assert ok.status_code == 200
    assert third_id != colleague_id


def test_my_tasks(client, session_factory, make_client, project_id):
    colleague_id = add_colleague(session_factory)
    review_id = upload_document(client, project_id, title="На согласовании", assignee_id=colleague_id).json()["id"]
    client.post(f"/documents/{review_id}/submit")
    upload_document(client, project_id, title="Просрочен", assignee_id=colleague_id, due_date="2020-01-01")
    upload_document(client, project_id, title="Черновик без срока", assignee_id=colleague_id)
    upload_document(client, project_id, title="Чужая задача")

    assignee = make_client()
    login(assignee, "b@x.ru")
    tasks = assignee.get("/tasks").json()
    assert sorted(t["title"] for t in tasks) == ["На согласовании", "Просрочен"]
    assert client.get("/tasks").json() == []


def test_documents_isolated_between_orgs(client, project_id, make_client):
    doc_id = upload_document(client, project_id, title="Секрет").json()["id"]
    other = make_client()
    register(other, email="z@x.ru", org_name="Чужая")

    assert other.get("/documents").json() == []
    assert other.get(f"/documents/{doc_id}").status_code == 404
    assert other.get(f"/documents/{doc_id}/download").status_code == 404
    assert other.post(f"/documents/{doc_id}/submit").status_code == 404
    assert other.post(f"/documents/{doc_id}/decision", json={"decision": "approved"}).status_code == 404
    assert other.post(
        f"/documents/{doc_id}/versions", files={"file": ("a.pdf", b"a", "application/pdf")}
    ).status_code == 404
    assert upload_document(other, project_id).status_code == 404
