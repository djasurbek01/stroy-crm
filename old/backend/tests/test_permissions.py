import pytest
from fastapi.routing import APIRoute

from app.main import app
from app.permissions import CAPS, ROLES, caps_for
from app.security import hash_password
from app.models import User
from tests.helpers import login, register

# Записывающие маршруты, которые намеренно открыты всем вошедшим. Всё остальное обязано иметь право.
OPEN_TO_ALL_ROLES = {
    ("POST", "/auth/register"), ("POST", "/auth/login"), ("POST", "/auth/logout"), ("POST", "/auth/logout-all"),
    ("POST", "/auth/password"), ("POST", "/auth/forgot"), ("POST", "/auth/reset"),
    ("POST", "/todos"), ("PATCH", "/todos/{todo_id}"),
    ("POST", "/telegram/link"), ("DELETE", "/telegram/link"),
    ("POST", "/public/leads/{key}"), ("POST", "/public/offers/{token}/accept"),
    ("POST", "/public/customer/{token}/chat"), ("POST", "/site-tasks/{task_id}/status"), ("POST", "/notifications/read"),
    ("POST", "/proj-docs/{doc_id}/visas/{visa_id}/decide"), ("POST", "/public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide"),
    ("POST", "/public/customer/{token}/tasks"), ("POST", "/public/customer/{token}/tasks/{task_id}/done"),  # публичная форма заявки, защищена лимитами и ловушкой для ботов
    # документы: у них своя логика (исполнитель, статус), права «documents.write» есть у всех ролей
    ("POST", "/projects/{project_id}/documents"), ("POST", "/documents/{document_id}/versions"),
    ("POST", "/documents/{document_id}/submit"), ("POST", "/documents/{document_id}/decision"),
    # удаление: право проверяется внутри обработчика по виду записи (см. test_lifecycle.test_who_may_delete_what)
    ("DELETE", "/deals/{item_id}"), ("DELETE", "/documents/{item_id}"), ("DELETE", "/contracts/{item_id}"),
    ("DELETE", "/purchases/{item_id}"), ("DELETE", "/counterparties/{item_id}"),
}

# (метод, путь, право). Путь с id 1: у роли с правом ответ 404/422, без права строго 403.
MATRIX = [
    ("PUT", "/projects/1/budget", "budget.write"), ("POST", "/projects/1/plan-items", "budget.write"), ("PATCH", "/plan-items/1", "budget.write"),
    ("DELETE", "/plan-items/1", "budget.write"), ("POST", "/plan-items/1/receive", "finance.write"),
    ("POST", "/materials", "materials.write"), ("PATCH", "/materials/1", "materials.write"), ("POST", "/projects/1/material-requests", "materials.request"),
    ("POST", "/material-requests/1/issue", "materials.issue"), ("POST", "/material-requests/1/to-purchase", "materials.write"),
    ("POST", "/material-requests/1/cancel", "materials.request"), ("POST", "/purchases/1/receive", "materials.write"),
    ("POST", "/materials/1/movements", "materials.write"),
    ("POST", "/projects/1/estimates", "estimates.write"), ("PUT", "/estimates/1", "estimates.write"), ("POST", "/estimates/1/new-version", "estimates.write"),
    ("POST", "/estimates/1/approve", "estimates.approve"), ("POST", "/estimates/1/apply-budget", "budget.write"), ("DELETE", "/estimates/1", "estimates.write"),
    ("POST", "/projects/1/inspections", "inspections.request"), ("POST", "/inspections/1/result", "inspections.perform"),
    ("POST", "/inspections/1/reinspect", "inspections.request"),
    ("PUT", "/projects/1/camera", "camera.write"), ("POST", "/projects/1/chat", "chat.write"),
    ("POST", "/projects/1/proj-docs", "pdocs.write"), ("POST", "/proj-docs/1/version", "pdocs.write"),
    ("POST", "/proj-docs/1/release", "pdocs.write"), ("DELETE", "/proj-docs/1", "pdocs.write"),
    ("POST", "/projects/1/reports", "reports.write"), ("DELETE", "/reports/1", "reports.write"),
    ("POST", "/projects/1/site-tasks", "sitetasks.write"), ("PATCH", "/site-tasks/1", "sitetasks.write"), ("DELETE", "/site-tasks/1", "sitetasks.write"),
    ("POST", "/projects/1/stages", "stages.write"), ("PATCH", "/work-stages/1", "stages.write"), ("DELETE", "/work-stages/1", "stages.write"),
    ("POST", "/projects/1/stages/template", "stages.write"), ("POST", "/projects/1/stages/1/shift", "stages.write"),
    ("POST", "/projects/1/customer-link", "projects.write"), ("DELETE", "/projects/1/customer-link", "projects.write"),
    ("POST", "/deals", "deals.write"), ("PATCH", "/deals/1", "deals.write"),
    ("POST", "/deals/1/move", "deals.write"), ("POST", "/deals/1/notes", "deals.write"),
    ("POST", "/pipelines", "pipelines.admin"), ("PATCH", "/pipelines/1", "pipelines.admin"),
    ("DELETE", "/pipelines/1", "pipelines.admin"), ("POST", "/pipelines/1/stages", "pipelines.admin"),
    ("PATCH", "/stages/1", "pipelines.admin"), ("POST", "/pipelines/1/stages/order", "pipelines.admin"),
    ("DELETE", "/stages/1", "pipelines.admin"), ("PUT", "/stages/1/automations", "pipelines.admin"),
    ("POST", "/counterparties", "contacts.write"), ("PATCH", "/counterparties/1", "contacts.write"),
    ("POST", "/projects", "projects.write"), ("PATCH", "/projects/1", "projects.write"),
    ("POST", "/projects/1/contracts", "contracts.write"), ("PATCH", "/contracts/1", "contracts.write"),
    ("POST", "/projects/1/purchases", "purchases.write"), ("PATCH", "/purchases/1", "purchases.write"),
    ("POST", "/projects/1/purchases/import", "purchases.write"),
    ("GET", "/payments", "money.read"), ("POST", "/payments/import", "money.write"),
    ("POST", "/payments/rematch", "money.write"), ("PATCH", "/payments/1", "money.write"),
    ("GET", "/export.xlsx", "money.read"), ("GET", "/export/contracts.csv", "money.read"),
    ("GET", "/analytics/funnel", "analytics.read"), ("PUT", "/analytics/goal", "goal.write"),
    ("POST", "/team", "team.manage"), ("POST", "/team/1/password", "team.manage"),
    ("POST", "/demo", "demo.manage"), ("DELETE", "/demo", "demo.manage"),
    ("GET", "/leads/settings", "leads.manage"), ("POST", "/leads/settings/rotate", "settings.manage"),
    ("POST", "/deals/1/accept", "leads.manage"), ("POST", "/deals/1/reject", "leads.manage"),
    ("POST", "/documents/recognize", "ai.use"),
    ("POST", "/workers", "payroll.write"), ("PATCH", "/workers/1", "payroll.write"), ("GET", "/workers", "timesheet.read"),
    ("PUT", "/timesheet", "timesheet.write"), ("GET", "/timesheet/summary", "payroll.read"),
    ("PUT", "/deals/1/offer", "deals.write"), ("POST", "/deals/1/offer/share", "deals.write"),
    ("POST", "/deals/1/offer/unshare", "deals.write"), ("GET", "/company", "deals.write"), ("PUT", "/company", "settings.manage"),
]


@pytest.fixture()
def crew(client, session_factory, make_client):
    """Организация с пятью сотрудниками, по одному на роль."""
    register(client)
    owner_id = client.get("/auth/me").json()["organization_id"]
    clients = {"owner": client}
    with session_factory() as db:
        for role in ROLES:
            if role == "owner":
                continue
            db.add(User(organization_id=owner_id, email=f"{role}@x.ru", password_hash=hash_password("secret123"), name=role, role=role))
        db.commit()
    for role in ROLES:
        if role != "owner":
            c = make_client()
            assert login(c, f"{role}@x.ru").status_code == 200
            clients[role] = c
    return clients


@pytest.mark.parametrize("method,path,cap", MATRIX, ids=[f"{m} {p}" for m, p, _ in MATRIX])
def test_every_role_gets_exactly_the_rights_it_should(crew, method, path, cap):
    for role, c in crew.items():
        response = c.request(method, path, json={} if method != "GET" else None)
        if role in CAPS[cap]:
            assert response.status_code != 403, f"{role} должен мочь {method} {path}"
        else:
            assert response.status_code == 403, f"{role} не должен мочь {method} {path}, а получил {response.status_code}"
            assert response.json() == {"detail": "forbidden"}


def _caps_of(route: APIRoute) -> set[str]:
    found = set()

    def walk(dependant):
        for sub in dependant.dependencies:
            cap = getattr(sub.call, "cap", None)
            if cap:
                found.add(cap)
            walk(sub)

    walk(route.dependant)
    return found


def test_no_write_route_is_left_unprotected_by_accident():
    unprotected = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods & {"POST", "PUT", "PATCH", "DELETE"}:
            if not _caps_of(route) and (method, route.path) not in OPEN_TO_ALL_ROLES:
                unprotected.append(f"{method} {route.path}")
    assert unprotected == [], f"Маршруты без проверки прав: {unprotected}"


def test_every_matrix_row_matches_a_real_route():
    real = {(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods}
    templated = {(m, p.replace("{project_id}", "1").replace("{deal_id}", "1")) for m, p in real}
    for method, path, _ in MATRIX:
        import re

        pattern = [rp for (rm, rp) in real if rm == method and re.fullmatch(re.sub(r"\{[^/]+\}", r"[^/]+", rp), path)]
        assert pattern, f"В матрице есть маршрут, которого нет: {method} {path}"


def test_me_reports_capabilities_and_money_is_hidden_from_foreman(crew):
    assert "money.read" in crew["accountant"].get("/auth/me").json()["can"]
    assert "money.read" not in crew["foreman"].get("/auth/me").json()["can"]
    assert crew["foreman"].get("/auth/me").json()["can"] == caps_for("foreman")
    assert crew["foreman"].get("/home").json()["money"] is None
    assert crew["buyer"].get("/home").json()["money"] is None
    assert crew["accountant"].get("/home").json()["money"] is not None
    assert crew["owner"].get("/home").json()["money"] is not None


def test_new_roles_can_be_added_by_owner_and_unknown_roles_cannot(client):
    register(client)
    for role in ("manager", "accountant"):
        r = client.post("/team", json={"email": f"{role}@x.ru", "name": role, "password": "secret123", "role": role})
        assert r.status_code == 201 and r.json()["role"] == role
    assert client.post("/team", json={"email": "boss@x.ru", "name": "Босс", "password": "secret123", "role": "owner"}).status_code == 422
    assert client.post("/team", json={"email": "x@x.ru", "name": "X", "password": "secret123", "role": "root"}).status_code == 422


def test_roles_can_still_do_their_daily_work(crew):
    owner = crew["owner"]
    project = owner.post("/projects", json={"name": "Дом"}).json()["id"]
    assert crew["foreman"].post(f"/projects/{project}/purchases", json={"item": "Арматура"}).status_code == 201
    assert crew["buyer"].post(f"/projects/{project}/contracts", json={"title": "Поставка"}).status_code == 201
    assert crew["manager"].post("/counterparties", json={"name": "Иванов", "kind": "customer"}).status_code == 201
    pipeline = owner.get("/pipelines").json()[0]
    assert crew["manager"].post("/deals", json={"pipeline_id": pipeline["id"], "title": "Дом"}).status_code == 201
    assert crew["foreman"].post("/deals", json={"pipeline_id": pipeline["id"], "title": "Дом"}).status_code == 403
    assert crew["accountant"].get("/payments").status_code == 200
    assert crew["accountant"].get("/export.xlsx").status_code == 200
    assert crew["buyer"].get("/export.xlsx").status_code == 403
    for role in ("foreman", "buyer", "manager", "accountant"):
        assert crew[role].get("/projects").status_code == 200
        assert crew[role].get("/documents").status_code == 200
        assert crew[role].post("/todos", json={"title": "Дело"}).status_code == 201
