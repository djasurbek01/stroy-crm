"""Справочник API в формате Markdown (docs/api/API.md). Собирается из кода тем же способом, что и схема OpenAPI.
Лимиты частоты и коды ошибок не переписываются руками: их находит разбор исходников."""
import ast
import inspect
import json
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI

from .api_docs_data import S, TAGS
from .openapi_docs import METHODS, error_messages, errors_for, route_table
from .permissions import CAPS, ROLES

ROUTERS_DIR = Path(__file__).parent / "routers"

# Что ограничивает каждый счётчик (ключ в коде -> пояснение). Нового счётчика здесь нет: тест напомнит дописать.
BUCKET_LABELS = {
    "register:ip": "Регистрация организации, на один IP",
    "login:email": "Вход: неудачные попытки на одну почту",
    "login:ip": "Вход: неудачные попытки с одного IP",
    "password:user": "Смена пароля, на пользователя",
    "forgot:ip": "Запрос сброса пароля, на один IP",
    "reset:ip": "Сброс пароля по токену из письма, на один IP",
    "lead:ip": "Заявка с сайта, на один IP",
    "lead:key": "Заявки на один ключ организации",
    "offer:ip": "Просмотр коммерческого предложения по ссылке, на один IP",
    "offer:accept": "Принятие предложения клиентом, на один IP",
    "customer:ip": "Страница заказчика, на один IP",
    "customer:task": "Просьбы заказчика подрядчику, на один IP",
    "customer:done": "Закрытие задач заказчиком, на один IP",
    "customer:visa": "Визы заказчика, на один IP",
    "customer:docfile": "Скачивание документов заказчиком, на один IP",
    "customer:file": "Скачивание фото и видео заказчиком, на один IP",
    "customer:chatpoll": "Чтение чата заказчиком, на один IP",
    "customer:chatsend": "Сообщения заказчика в чат, на один IP",
}


def _value(node, glob):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return glob.get(node.id)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "timedelta":
        return timedelta(**{kw.arg: _value(kw.value, glob) for kw in node.keywords})
    return None


def rate_limits() -> dict[str, tuple[int, int]]:
    """{счётчик: (сколько запросов, за сколько секунд)}: все вызовы ratelimit.check в исходниках."""
    found: dict[str, tuple[int, int]] = {}
    import importlib

    for path in sorted(ROUTERS_DIR.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module = importlib.import_module(f"app.routers.{path.stem}")
        glob = vars(module)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        wrappers: dict[str, tuple[list[str], int, int, timedelta]] = {}  # функция -> (параметры, где счётчик, где лимит, окно)
        for func in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            params = [a.arg for a in func.args.args]
            for node in ast.walk(func):
                if not _is_check(node):
                    continue
                bucket_arg, limit_arg, window = node.args[1], node.args[3], _value(node.args[4], glob)
                bucket, limit = _value(bucket_arg, glob), _value(limit_arg, glob)
                if isinstance(bucket, str) and isinstance(limit, int) and isinstance(window, timedelta):
                    found[bucket] = (limit, int(window.total_seconds()))
                elif (
                    isinstance(bucket_arg, ast.Name) and bucket_arg.id in params and isinstance(limit_arg, ast.Name)
                    and limit_arg.id in params and isinstance(window, timedelta)
                ):  # счётчик и лимит приходят параметрами вспомогательной функции
                    wrappers[func.name] = (params, params.index(bucket_arg.id), params.index(limit_arg.id), window)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in wrappers:
                params, b_idx, l_idx, window = wrappers[node.func.id]
                if len(node.args) > max(b_idx, l_idx):
                    bucket, limit = _value(node.args[b_idx], glob), _value(node.args[l_idx], glob)
                    if isinstance(bucket, str) and isinstance(limit, int):
                        found[bucket] = (limit, int(window.total_seconds()))
    return dict(sorted(found.items()))


def _is_check(node) -> bool:
    return (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "check"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "ratelimit" and len(node.args) >= 5
    )


def _window(seconds: int) -> str:
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return "1 час" if hours == 1 else f"{hours} ч"
    return f"{seconds // 60} мин"


def error_index(app: FastAPI) -> dict[str, dict]:
    """{код: {"statuses": {...}, "ops": [...]}} по всем маршрутам."""
    index: dict[str, dict] = {}
    for key, info in route_table(app).items():
        for status, code in errors_for(key, info):
            slot = index.setdefault(code, {"statuses": set(), "ops": []})
            slot["statuses"].add(status)
            slot["ops"].append(key)
    return index


def _row(*cells) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |"


def render(app: FastAPI, spec: dict) -> str:
    table = route_table(app)
    messages = error_messages()
    out: list[str] = []
    w = out.append

    w("# Стройка CRM: справочник API")
    w("")
    w("Этот файл собирается из кода автоматически (`python scripts/export_openapi.py`), поэтому он не расходится с сервером. "
      "Правки нужно вносить в тексты `backend/app/api_docs_data.py` и `api_docs_extra.py`, а не в этот файл.")
    w("")
    w("Где что лежит:")
    w("")
    w("| Что | Где |")
    w("|---|---|")
    w("| Интерактивная документация (Swagger UI) | `GET /docs` на любом запущенном сервере, например `http://127.0.0.1:8000/docs` |")
    w("| Схема OpenAPI 3.1 из работающего сервера | `GET /openapi.json` |")
    w("| Схема OpenAPI 3.1 файлом | `docs/api/openapi.json` (импортируется в Postman, Insomnia, генераторы клиентов) |")
    w("| Этот справочник | `docs/api/API.md` |")
    w("")

    w("## Быстрый старт")
    w("")
    w("Вход держится на cookie `token`. API-ключей и заголовка `Authorization` нет. В `curl` cookie сохраняется в файл (`-c`) и отправляется обратно (`-b`).")
    w("")
    w("```bash")
    w("BASE=http://127.0.0.1:8000")
    w("")
    w("# 1. Новая организация и владелец (или POST /auth/login для существующего пользователя)")
    w("curl -c jar.txt -H 'Content-Type: application/json' \\")
    w("  -d '{\"email\":\"owner@example.com\",\"password\":\"Kirpich-2026-Dom\",\"name\":\"Иван Петров\",\"org_name\":\"ДомоСтрой\"}' \\")
    w("  $BASE/auth/register")
    w("")
    w("# 2. Создать объект")
    w("curl -b jar.txt -H 'Content-Type: application/json' -d '{\"name\":\"Дом на Лесной\",\"address\":\"Екатеринбург, Лесная 5\"}' $BASE/projects")
    w("")
    w("# 3. Загрузить документ с цепочкой виз (multipart)")
    w("curl -b jar.txt -F title='Раздел КР' \\")
    w("  -F chain='[{\"label\":\"Главный инженер\"},{\"label\":\"Заказчик\",\"side\":\"customer\"}]' \\")
    w("  -F file=@kr.pdf $BASE/projects/1/proj-docs")
    w("")
    w("# 4. Дать заказчику ссылку и посмотреть то, что видит он (вход не нужен)")
    w("curl -b jar.txt -X POST $BASE/projects/1/customer-link")
    w("curl $BASE/public/customer/<токен из ответа>")
    w("```")
    w("")
    w("Запросы из `curl` и серверного кода проходят проверку `Origin` (заголовка нет). Запросы из браузера со сторонней страницы блокируются: CORS на сервере не включён.")
    w("")

    w("## Роли и права")
    w("")
    w("Сервер проверяет право на каждом изменяющем адресе. Интерфейс только прячет кнопки. Свои права пользователь видит в `GET /auth/me`, поле `can`.")
    w("")
    w("| Право | " + " | ".join(ROLES) + " |")
    w("|---|" + "---|" * len(ROLES))
    for cap in sorted(CAPS):
        w(_row(f"`{cap}`", *["да" if role in CAPS[cap] else "" for role in ROLES]))
    w("")
    w("Роли: `owner` владелец, `manager` менеджер по продажам, `foreman` прораб, `buyer` снабженец, `accountant` бухгалтер.")
    w("")

    w("## Лимиты частоты")
    w("")
    w("При превышении сервер отвечает 429 `too_many_attempts` с заголовком `Retry-After` (секунды). Счётчики хранятся в базе и переживают перезапуск. "
      "Список собран разбором кода.")
    w("")
    w("| Что ограничено | Запросов | За какое время |")
    w("|---|---|---|")
    for bucket, (limit, seconds) in rate_limits().items():
        w(_row(BUCKET_LABELS.get(bucket, bucket), limit, _window(seconds)))
    w("")
    w("Отдельно: распознавание документов ИИ ограничено числом в сутки на организацию (`STROY_AI_DAILY_LIMIT`, по умолчанию 30), ответ 429 `ai_limit_reached`.")
    w("")

    w("## Каталог операций")
    w("")
    by_tag: dict[str, list[tuple[str, str]]] = {}
    for path, item in spec["paths"].items():
        for method in METHODS:
            op = item.get(method)
            if op:
                by_tag.setdefault((op.get("tags") or ["без группы"])[0], []).append((method.upper(), path))
    for tag in list(TAGS) + [t for t in by_tag if t not in TAGS]:
        if tag not in by_tag:
            continue
        w(f"### {tag}")
        w("")
        if tag in TAGS:
            w(TAGS[tag])
            w("")
        w("| Метод | Адрес | Что делает | Доступ |")
        w("|---|---|---|---|")
        for method, path in by_tag[tag]:
            info = table.get(f"{method} {path}", {})
            access = f"право `{info['cap']}`" if info.get("cap") else ("вход" if info.get("auth") else "без входа")
            w(_row(method, f"`{path}`", S.get(f"{method} {path}", ("", ""))[0], access))
        w("")

    w("## Справочник кодов ошибок")
    w("")
    w("Бизнес-ошибка приходит как `{\"detail\": \"код\"}`. Коды и статусы найдены разбором кода обработчиков и вложенных проверок (`own_project`, проверки лимитов и т. п.). "
      "Тексты в колонке «Смысл» те же, что показывает интерфейс; пусто там, где интерфейс текст не показывает.")
    w("")
    w("| Код | Статус | Смысл | Где встречается |")
    w("|---|---|---|---|")
    index = error_index(app)
    for code in sorted(index):
        slot = index[code]
        ops = sorted(set(slot["ops"]))
        where = ", ".join(f"`{o}`" for o in ops[:3]) + (f" и ещё {len(ops) - 3}" if len(ops) > 3 else "")
        w(_row(f"`{code}`", ", ".join(str(s) for s in sorted(slot["statuses"])), messages.get(code, ""), where))
    w("")
    w("Кроме перечисленных, на любой адрес с телом запроса возможен 422 в стандартном виде FastAPI (ошибка формата поля).")
    w("")

    w("## Чего не хватает и на что обратить внимание")
    w("")
    for item in limitations(app, spec):
        w(f"* {item}")
    w("")
    return "\n".join(out)


def limitations(app: FastAPI, spec: dict) -> list[str]:
    """Честный список пробелов. Часть пунктов вычисляется из схемы, чтобы не устаревать."""
    unpaged = []
    for path, item in spec["paths"].items():
        op = item.get("get")
        if not op:
            continue
        schema = op["responses"].get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
        if schema.get("type") == "array" and not {"limit", "offset"} <= {p["name"] for p in op.get("parameters", [])}:
            unpaged.append(f"`{path}`")
    inferred = sorted(
        f"{m.upper()} {p}" for p, item in spec["paths"].items() for m, op in item.items()
        if m in METHODS and any(c.get("x-schema-inferred") for r in op.get("responses", {}).values() for c in r.get("content", {}).values())
    )
    return [
        "**Только вход по паролю.** Нет API-ключей, токенов для интеграций, OAuth. Интеграция работает от имени реального пользователя: создайте для неё отдельного сотрудника с нужной ролью и входите его почтой и паролем. Cookie живёт 7 суток, потом нужен новый вход.",
        "**Нет версий API.** Версия в схеме (`1.0.0`) условная: адреса могут меняться вместе с приложением. Закрепляйте интеграцию за конкретной сборкой (`GET /health`, поле `build`).",
        "**Нет вебхуков.** Узнать о новых событиях можно только опросом (в интерфейсе чат опрашивается раз в 8 секунд) или через Telegram-уведомления сотрудников.",
        "**CORS не включён.** Из браузера на стороннем сайте вызывать API нельзя, только серверным кодом.",
        "**Нет постраничности** у списков: " + (", ".join(unpaged) if unpaged else "таких нет") + ". Они отдают всё сразу.",
        f"**Схемы {len(inferred)} ответов выведены из реальных примеров**, а не из моделей кода (в коде эти адреса отдают словарь без описанной модели). "
        "Поля, которых не было в примере, в схему не попали; поля со значением `null` в примере описаны как `null`; пустые списки в примере описаны без вида элементов. Список: " + ", ".join(f"`{o}`" for o in inferred) + ".",
        "**Примеры собраны на пустой тестовой базе** (`scripts/capture_api_examples.py`): числа, имена и номера условные. Для адресов, которые нельзя прогнать без внешних сервисов (Telegram, ИИ, почта), пример взят из кода или отсутствует (сброс пароля, распознавание документа, скачивание файлов).",
        "**Список ошибок собран разбором кода.** Он может не включать ошибку, которую обработчик вызывает через динамически выбранную функцию. Если вы встретили неописанный код, смотрите `detail` в ответе: он стабилен.",
        "**Часовые пояса.** Время приходит то без пояса (значения в UTC), то с `+00:00`. Даты без времени (`due_date`, `work_date`) пояса не имеют.",
        "**Два вида «этапов».** `/stages/{id}` относится к воронке сделок, `/work-stages/{id}` к графику работ объекта. Названия схожи, но это разные сущности.",
        "**Уведомления и вложения вне HTTP.** Telegram-бот, письма и очередь уведомлений в этот справочник не входят: это не публичный API.",
        "**Документация открыта всем.** `GET /docs` и `GET /openapi.json` отдаются без входа. Чтобы закрыть их на боевом сервере, задайте переменную окружения `STROY_DOCS=0` и перезапустите приложение.",
    ]


def write_all(app: FastAPI, out_dir: Path) -> dict[str, str]:
    from .openapi_docs import build

    spec = build(app)
    files = {
        "openapi.json": json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        "API.md": render(app, spec) + "\n",
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out_dir / name).write_text(text, encoding="utf-8", newline="\n")
    return files
