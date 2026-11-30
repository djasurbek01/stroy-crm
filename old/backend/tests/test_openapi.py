"""Документация API не должна отставать от кода: новый маршрут без описания, устаревший файл или битая страница Swagger роняют тест."""
import json
import re
from pathlib import Path

from app import api_reference, openapi_docs
from app.api_docs_data import S, TAGS
from app.main import app

DOCS = Path(__file__).resolve().parents[2] / "docs" / "api"
METHODS = openapi_docs.METHODS


def _ops(spec):
    return {f"{m.upper()} {p}": op for p, item in spec["paths"].items() for m, op in item.items() if m in METHODS}


def test_every_route_is_described_and_nothing_extra():
    spec = app.openapi()
    ops = _ops(spec)
    missing = sorted(set(ops) - set(S))
    stale = sorted(set(S) - set(ops))
    assert not missing, f"нет описания в api_docs_data.py: {missing}"
    assert not stale, f"описание есть, а маршрута нет: {stale}"
    assert all(op.get("summary") for op in ops.values())


def test_every_tag_is_described():
    spec = app.openapi()
    used = {t for op in _ops(spec).values() for t in op.get("tags", [])}
    assert used <= set(TAGS), f"нет описания у групп: {sorted(used - set(TAGS))}"


def test_authentication_is_declared_exactly_where_the_code_requires_it():
    spec = app.openapi()
    assert spec["components"]["securitySchemes"]["cookieAuth"]["in"] == "cookie"
    table = openapi_docs.route_table(app)
    for key, op in _ops(spec).items():
        secured = op.get("security") == [{"cookieAuth": []}]
        assert secured == table[key]["auth"], key
        if key.split(" ", 1)[1].startswith("/public/"):
            assert op["security"] == [], f"публичный адрес помечен как закрытый: {key}"


def test_permissions_in_docs_match_the_real_permission_table():
    spec = app.openapi()
    table = openapi_docs.route_table(app)
    for key, op in _ops(spec).items():
        cap = table[key]["cap"]
        assert op.get("x-required-permission") == cap, key
        if cap:
            assert "403" in op["responses"], key


def test_error_codes_are_listed_from_the_handlers():
    ops = _ops(app.openapi())
    creating = ops["POST /projects/{project_id}/stages"]["responses"]
    assert {"401", "403", "404", "422"} <= set(creating)
    assert "dates_order" in creating["422"]["content"]["application/json"]["examples"]
    assert "project_not_found" in creating["404"]["content"]["application/json"]["examples"]
    assert "stages_exist" in ops["POST /projects/{project_id}/stages/template"]["responses"]["409"]["content"]["application/json"]["examples"]
    assert "too_many_attempts" in ops["POST /auth/login"]["responses"]["429"]["content"]["application/json"]["examples"]
    # ошибка из словаря, которую разбор кода не видит, добавлена вручную
    assert "ai_unavailable" in ops["POST /documents/recognize"]["responses"]["502"]["content"]["application/json"]["examples"]


def test_examples_belong_to_real_routes_and_have_real_shape():
    examples = json.loads(openapi_docs.EXAMPLES_PATH.read_text(encoding="utf-8"))
    ops = _ops(app.openapi())
    assert set(examples) <= set(ops), f"примеры к несуществующим маршрутам: {sorted(set(examples) - set(ops))}"
    assert len(examples) >= 100
    # примеры не содержат живых секретов и случайных токенов
    text = json.dumps(examples, ensure_ascii=False)
    assert not re.search(r"customer/(?!Xk2b9TqLw0pVnA7rYc3dEg)[\w-]{16,}", text)
    # примеры подставлены в схему
    me = ops["GET /auth/me"]["responses"]["200"]["content"]["application/json"]
    assert me["example"]["role"] == "owner"
    login = ops["POST /auth/login"]["requestBody"]["content"]["application/json"]
    assert login["example"]["email"] == "owner@example.com"


def test_untyped_responses_get_a_schema_inferred_from_the_real_example():
    ops = _ops(app.openapi())
    media = ops["GET /home"]["responses"]["200"]["content"]["application/json"]
    assert media.get("x-schema-inferred") is True and media["schema"]["type"] == "object"
    assert "properties" in media["schema"]


def test_file_endpoints_declare_binary_responses():
    ops = _ops(app.openapi())
    xlsx = ops["GET /export.xlsx"]["responses"]["200"]["content"]
    assert list(xlsx)[0].startswith("application/vnd.openxmlformats")
    assert xlsx[list(xlsx)[0]]["schema"]["format"] == "binary"


def test_paging_header_is_documented_for_paged_lists():
    ops = _ops(app.openapi())
    assert "X-Total-Count" in ops["GET /documents"]["responses"]["200"]["headers"]


def test_committed_openapi_and_reference_are_up_to_date():
    spec = openapi_docs.build(app)
    committed = json.loads((DOCS / "openapi.json").read_text(encoding="utf-8"))
    assert committed == spec, "docs/api/openapi.json устарел: запустите python scripts/export_openapi.py"
    reference = (DOCS / "API.md").read_text(encoding="utf-8")
    assert reference == api_reference.render(app, spec) + "\n", "docs/api/API.md устарел: запустите python scripts/export_openapi.py"


def test_rate_limit_table_covers_every_counter_in_the_code():
    found = api_reference.rate_limits()
    assert {"customer:visa", "customer:docfile", "login:email", "register:ip"} <= set(found)
    unlabeled = sorted(set(found) - set(api_reference.BUCKET_LABELS))
    assert not unlabeled, f"нет пояснения для счётчиков: {unlabeled}"
    assert found["login:email"] == (5, 900)


def test_swagger_ui_is_served_from_our_own_files(client):
    page = client.get("/docs")
    assert page.status_code == 200 and "swagger-ui" in page.text
    # внешних сайтов нет: иначе строгая защита страницы (CSP) их заблокирует
    assert not re.search(r"""(src|href)=["']https?://""", page.text)
    assert "script-src 'self'" in page.headers["content-security-policy"]
    for asset in re.findall(r"""(?:src|href)=["'](/swagger/[^"']+)["']""", page.text):
        assert client.get(asset).status_code == 200, asset
    assert client.get("/swagger/swagger-init.js").status_code == 200
    schema = client.get("/openapi.json")
    assert schema.status_code == 200 and schema.json()["openapi"].startswith("3.1")
    assert client.get("/redoc").status_code == 404  # второй встроенный просмотрщик не подключён: ему нужны внешние сайты


def test_docs_can_be_switched_off_with_an_environment_variable():
    import os
    import subprocess
    import sys

    code = (
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "c = TestClient(app)\n"
        "print(c.get('/docs').status_code, c.get('/openapi.json').status_code, c.get('/health').status_code)\n"
    )
    env = {**os.environ, "STROY_DOCS": "0", "STROY_DB": "sqlite://", "PYTHONUTF8": "1"}
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.split()[-3:] == ["404", "404", "200"], out.stdout + out.stderr
