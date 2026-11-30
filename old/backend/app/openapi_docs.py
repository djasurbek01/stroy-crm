"""Сборка документации API (OpenAPI 3.1 и страница Swagger UI).

Схема берётся из самого приложения, то есть из реальных маршрутов и моделей, поэтому она не может разойтись с кодом.
Здесь к ней добавляются: описания (api_docs_data.py), способ входа, нужные права, возможные ошибки
(собираются разбором кода обработчиков) и настоящие примеры запросов и ответов (api_examples.json).
Бизнес-логику и сами маршруты этот модуль не меняет.
"""
import ast
import inspect
import json
import re
import textwrap
from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute

from .api_docs_data import S, TAGS
from .api_docs_extra import EXTRA_ERRORS, FILE_RESPONSES, INFO_DESCRIPTION, MANUAL_RESPONSES, STATUS_TEXT
from .deps import current_user
from .permissions import CAPS

API_VERSION = "1.0.0"
HERE = Path(__file__).parent
EXAMPLES_PATH = HERE / "api_examples.json"
LABELS_PATH = HERE / "static" / "js" / "labels.js"
METHODS = ("get", "post", "put", "patch", "delete")


# ---------- что известно о маршрутах ----------

def _walk_deps(dependant, found: dict) -> None:
    if dependant.call is current_user:
        found["auth"] = True
    cap = getattr(dependant.call, "cap", None)
    if cap:
        found["cap"] = cap
        found["auth"] = True
    for sub in dependant.dependencies:
        _walk_deps(sub, found)


def route_table(app: FastAPI) -> dict[str, dict]:
    """'GET /путь' -> {auth, cap, endpoint}. Один маршрут с несколькими методами раскладывается по методам."""
    table = {}
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        info = {"auth": False, "cap": None}
        _walk_deps(route.dependant, info)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            table[f"{method} {route.path}"] = {**info, "endpoint": route.endpoint}
    return table


# ---------- возможные ошибки: разбор кода обработчиков ----------

def _detail_text(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):  # f"{вид}_not_found"
        return "".join(p.value if isinstance(p, ast.Constant) else "<вид>" for p in node.values)
    return None


def _scan(func, seen: set, depth: int = 0) -> set[tuple[int, str]]:
    if func in seen or depth > 3:
        return set()
    seen.add(func)
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    except (OSError, TypeError, SyntaxError):
        return set()
    found: set[tuple[int, str]] = set()
    glob = getattr(func, "__globals__", {})
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        name = callee.id if isinstance(callee, ast.Name) else callee.attr if isinstance(callee, ast.Attribute) else None
        if name == "HTTPException":
            status = None
            detail = None
            if node.args and isinstance(node.args[0], ast.Constant):
                status = node.args[0].value
            for kw in node.keywords:
                if kw.arg == "status_code" and isinstance(kw.value, ast.Constant):
                    status = kw.value.value
                elif kw.arg == "detail":
                    detail = _detail_text(kw.value)
            if isinstance(status, int) and detail:
                found.add((status, detail))
            continue
        target = None
        if isinstance(callee, ast.Name):
            target = glob.get(callee.id)
        elif isinstance(callee, ast.Attribute) and isinstance(callee.value, ast.Name):
            target = getattr(glob.get(callee.value.id), callee.attr, None)
        if inspect.isfunction(target) and (target.__module__ or "").startswith("app"):
            found |= _scan(target, seen, depth + 1)
    return found


def errors_for(key: str, info: dict) -> list[tuple[int, str]]:
    found = _scan(info["endpoint"], set())
    found |= set(EXTRA_ERRORS.get(key, []))
    if info["auth"]:
        found.add((401, "not_authenticated"))
    if info["cap"]:
        found.add((403, "forbidden"))
    return sorted(found)


def error_messages() -> dict[str, str]:
    """Человеческие тексты кодов ошибок: те же, что показывает интерфейс."""
    if not LABELS_PATH.exists():
        return {}
    text = LABELS_PATH.read_text(encoding="utf-8")
    start = text.find("const ERRORS = {")
    end = text.find("\n};", start)
    block = text[start:end] if start >= 0 and end > start else ""
    return {m.group(1): m.group(2).replace("\\'", "'") for m in re.finditer(r"^\s+(\w+):\s*'((?:[^'\\]|\\.)*)',?\s*$", block, re.M)}


# ---------- примеры ----------

def _load_examples() -> dict:
    if not EXAMPLES_PATH.exists():
        return {}
    return json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))


def infer_schema(value) -> dict:
    """Схема по реальному ответу сервера, там где в коде нет модели ответа."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        return {"type": "array", "items": infer_schema(value[0]) if value else {}}
    if isinstance(value, dict):
        return {"type": "object", "properties": {k: infer_schema(v) for k, v in value.items()}}
    return {}


def _is_empty_schema(schema) -> bool:
    return not schema or schema == {}


# ---------- сборка ----------

def build(app: FastAPI) -> dict:
    spec = get_openapi(
        title="Стройка CRM API",
        version=API_VERSION,
        description=INFO_DESCRIPTION,
        routes=app.routes,
        tags=[{"name": name, "description": text} for name, text in TAGS.items()],
        servers=[{"url": "/", "description": "Тот же сервер, с которого открыта документация"}],
    )
    components = spec.setdefault("components", {})
    components.setdefault("securitySchemes", {})["cookieAuth"] = {
        "type": "apiKey",
        "in": "cookie",
        "name": "token",
        "description": "Cookie `token` выдаётся при входе (`POST /auth/login`, `POST /auth/register`). Живёт 7 суток.",
    }
    components.setdefault("schemas", {})["ErrorOut"] = {
        "type": "object",
        "title": "ErrorOut",
        "required": ["detail"],
        "properties": {"detail": {"type": "string", "description": "Код ошибки, например `project_not_found`."}},
        "example": {"detail": "project_not_found"},
    }

    routes = route_table(app)
    examples = _load_examples()
    messages = error_messages()
    roles_of = {cap: ", ".join(roles) for cap, roles in CAPS.items()}

    for path, item in spec["paths"].items():
        for method in METHODS:
            op = item.get(method)
            if op is None:
                continue
            key = f"{method.upper()} {path}"
            info = routes.get(key)
            summary, text = S.get(key, ("", ""))
            if summary:
                op["summary"] = summary
            lines = [text] if text else []
            if info and info["cap"]:
                lines.append(f"**Нужно право** `{info['cap']}` (роли: {roles_of[info['cap']]}).")
            elif info and info["auth"]:
                lines.append("**Нужен вход.** Подходит любая роль; если право проверяется внутри, это сказано выше.")
            else:
                lines.append("**Вход не нужен.**")
            op["description"] = "\n\n".join(lines)
            op["security"] = [{"cookieAuth": []}] if info and info["auth"] else []
            if info and info["cap"]:
                op["x-required-permission"] = info["cap"]

            _add_errors(op, key, info, messages)
            _add_paging_header(op)
            _add_examples(op, key, examples.get(key))
            _add_special_responses(op, key)

    spec["info"]["x-generated-from-code"] = True
    return spec


def _add_errors(op: dict, key: str, info: dict | None, messages: dict) -> None:
    if not info:
        return
    by_status: dict[int, list[str]] = {}
    for status, code in errors_for(key, info):
        by_status.setdefault(status, []).append(code)
    for status, codes in sorted(by_status.items()):
        responses = op.setdefault("responses", {})
        slot = responses.setdefault(str(status), {})
        slot["description"] = STATUS_TEXT.get(status, "Ошибка")
        media = {"schema": {"$ref": "#/components/schemas/ErrorOut"}, "examples": {}}
        for code in codes:
            media["examples"][code] = {
                "summary": code,
                "description": messages.get(code, ""),
                "value": {"detail": code},
            }
        if status == 422:
            validation = slot.get("content", {}).get("application/json", {}).get("schema")
            if validation:
                media["schema"] = {"oneOf": [validation, {"$ref": "#/components/schemas/ErrorOut"}]}
                media["examples"]["validation"] = {
                    "summary": "Ошибка формата поля",
                    "value": {"detail": [{"type": "missing", "loc": ["body", "<поле>"], "msg": "Field required", "input": {}}]},
                }
        slot["content"] = {"application/json": media}
        if status == 429:
            slot["headers"] = {"Retry-After": {"description": "Через сколько секунд можно повторить.", "schema": {"type": "integer"}}}
    # если у операции есть ошибки проверки, но других 422 в коде нет, стандартный ответ FastAPI остаётся как есть


def _add_paging_header(op: dict) -> None:
    names = {p["name"] for p in op.get("parameters", []) if p.get("in") == "query"}
    if {"limit", "offset"} <= names:
        ok = op.get("responses", {}).get("200")
        if ok is not None:
            ok.setdefault("headers", {})["X-Total-Count"] = {
                "description": "Общее число записей без учёта limit и offset.",
                "schema": {"type": "integer"},
            }


def _add_examples(op: dict, key: str, ex: dict | None) -> None:
    if not ex:
        return
    body = op.get("requestBody", {}).get("content", {}).get("application/json")
    if body is not None and "request" in ex:
        body["example"] = ex["request"]
    status = str(ex.get("status", 200))
    response = op.get("responses", {}).get(status)
    if response is None:
        return
    if "response" in ex:
        media = response.setdefault("content", {}).setdefault("application/json", {})
        if _is_empty_schema(media.get("schema")):
            schema = infer_schema(ex["response"])
            schema["description"] = "Схема выведена из реального ответа сервера: в коде для этого ответа нет описанной модели."
            media["schema"] = schema
            media["x-schema-inferred"] = True
        media["example"] = ex["response"]
    if ex.get("note"):
        response["description"] = f"{response.get('description', '')} {ex['note']}".strip()


def _add_special_responses(op: dict, key: str) -> None:
    if key in FILE_RESPONSES:
        mime, text = FILE_RESPONSES[key]
        ok = op["responses"]["200"]
        ok["description"] = text
        ok["content"] = {mime: {"schema": {"type": "string", "format": "binary"}}}
    manual = MANUAL_RESPONSES.get(key)
    if manual:
        ok = op["responses"]["200"]
        ok["description"] = manual["description"]
        ok["content"] = {"application/json": {"schema": manual["schema"]}}


def cached_openapi(app: FastAPI) -> dict:
    if app.openapi_schema is None:
        app.openapi_schema = build(app)
    return app.openapi_schema


# ---------- страница Swagger UI ----------

SWAGGER_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <title>Стройка CRM: документация API</title>
  <link rel="stylesheet" href="/swagger/swagger-ui.css">
  <link rel="icon" href="/swagger/favicon-32x32.png">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="/swagger/swagger-ui-bundle.js"></script>
  <script src="/swagger/swagger-init.js"></script>
</body>
</html>
"""


def install(app: FastAPI) -> None:
    """Подключает /docs. Файлы Swagger UI лежат у нас (static/swagger), внешние сайты не нужны: защита страницы остаётся строгой."""
    app.openapi = lambda: cached_openapi(app)

    @app.get("/docs", include_in_schema=False)
    def swagger_ui() -> HTMLResponse:
        return HTMLResponse(SWAGGER_HTML)
