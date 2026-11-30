"""Собирает настоящие примеры запросов и ответов для документации API.

Запускает приложение внутри процесса на пустой временной базе, проходит по основным сценариям и записывает
первый успешный запрос и ответ по каждому адресу в backend/app/api_examples.json. Ничего не выдумывается:
в файл попадает то, что сервер реально ответил. Время и токены заменяются на постоянные значения,
чтобы файл не менялся при каждом запуске.

Запуск из папки stroy-crm:  python scripts/capture_api_examples.py
"""
import io
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app import config  # noqa: E402
from app.db import Base, configure_engine  # noqa: E402
from app.deps import get_db  # noqa: E402
from app.main import app  # noqa: E402

OUT = ROOT / "backend" / "app" / "api_examples.json"
FIXED_TIME = "2026-01-15T10:30:00"
PASSWORD = "Kirpich-2026-Dom"

tmp = tempfile.TemporaryDirectory()
config.STORAGE_DIR = str(Path(tmp.name) / "storage")
config.BCRYPT_ROUNDS = 4

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
configure_engine(engine, foreign_keys=True)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = _db

examples: dict[str, dict] = {}


def _clean(value):
    """Постоянные значения вместо времени и токенов."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in ("token", "customer_token", "key") and isinstance(v, str):
                out[k] = "Xk2b9TqLw0pVnA7rYc3dEg"
            else:
                out[k] = _clean(v)
        return out
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str) and re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", value):
        return FIXED_TIME
    if isinstance(value, str):
        return re.sub(r"(\b[kt]=|start=|leads/|customer/|offers/)[\w-]{16,}", r"\g<1>Xk2b9TqLw0pVnA7rYc3dEg", value)
    return value


class Client:
    def __init__(self):
        self.c = TestClient(app)

    def call(self, key, method, url, json_body=None, data=None, files=None, params=None, expect=None):
        r = self.c.request(method, url, json=json_body, data=data, files=files, params=params)
        if key and r.status_code < 400 and key not in examples:
            ctype = r.headers.get("content-type", "")
            body = r.json() if ctype.startswith("application/json") and r.content else None
            entry = {"status": r.status_code}
            if body is not None:
                entry["response"] = _clean(body)
            if "x-total-count" in r.headers:
                entry["x_total_count"] = int(r.headers["x-total-count"])
            if json_body is not None:
                entry["request"] = _clean(json_body)
            elif data:
                entry["request_form"] = _clean(dict(data))
            if params:
                entry["query"] = dict(params)
            examples[key] = entry
        if expect is not None:
            assert r.status_code == expect, (method, url, r.status_code, r.text[:300])
        return r


anon = Client()
A = Client()
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200

# --- без входа ---
anon.call("GET /health", "GET", "/health", expect=200)
anon.call("GET /auth/config", "GET", "/auth/config", expect=200)

# --- вход и пользователь ---
A.call("POST /auth/register", "POST", "/auth/register",
       {"email": "owner@example.com", "password": PASSWORD, "name": "Иван Петров", "org_name": "ДомоСтрой"}, expect=201)
B = Client()
B.call("POST /auth/login", "POST", "/auth/login", {"email": "owner@example.com", "password": PASSWORD}, expect=200)
A.call("GET /auth/me", "GET", "/auth/me", expect=200)
from app.models import Organization  # noqa: E402

with Session() as _db:  # пакет «Бизнес», чтобы показать несколько воронок
    _org = _db.query(Organization).first()
    _org.plan = "business"
    _db.commit()
anon.call("POST /auth/forgot", "POST", "/auth/forgot", {"email": "owner@example.com"}, expect=202)

# --- объекты ---
p1 = A.call("POST /projects", "POST", "/projects", {"name": "Дом на Лесной", "address": "Екатеринбург, ул. Лесная, 5", "status": "in_progress", "start_date": "2026-03-01"}, expect=201).json()["id"]
A.call("GET /projects", "GET", "/projects", expect=200)
A.call("GET /projects/{project_id}", "GET", f"/projects/{p1}", expect=200)
A.call("PATCH /projects/{project_id}", "PATCH", f"/projects/{p1}", {"end_date": "2026-11-30"}, expect=200)
p2 = A.call(None, "POST", "/projects", {"name": "Баня на участке"}, expect=201).json()["id"]

# --- контрагенты ---
c1 = A.call("POST /counterparties", "POST", "/counterparties", {"name": "ООО Кирпичный завод", "kind": "supplier", "inn": "6670000001", "phone": "+7 343 000-00-01"}, expect=201).json()["id"]
A.call("GET /counterparties", "GET", "/counterparties", params={"q": "кирпич", "limit": 50}, expect=200)
A.call("GET /counterparties/{counterparty_id}", "GET", f"/counterparties/{c1}", expect=200)
A.call("PATCH /counterparties/{counterparty_id}", "PATCH", f"/counterparties/{c1}", {"email": "zakaz@kirpich.example"}, expect=200)

# --- команда ---
team = A.call("POST /team", "POST", "/team", {"email": "foreman@example.com", "name": "Пётр Сидоров", "password": PASSWORD, "role": "foreman"}, expect=201).json()
A.call("GET /team", "GET", "/team", expect=200)
A.call("POST /team/{user_id}/password", "POST", f"/team/{team['id']}/password", {"password": "Novyj-Parol-2027"}, expect=204)

# --- договоры, закупки ---
k1 = A.call("POST /projects/{project_id}/contracts", "POST", f"/projects/{p1}/contracts", {"title": "Договор поставки кирпича", "counterparty_id": c1, "amount": 480000, "status": "signed", "due_date": "2026-06-30"}, expect=201).json()["id"]
A.call("GET /contracts", "GET", "/contracts", params={"project_id": p1}, expect=200)
A.call("GET /contracts/{contract_id}", "GET", f"/contracts/{k1}", expect=200)
A.call("PATCH /contracts/{contract_id}", "PATCH", f"/contracts/{k1}", {"status": "closed"}, expect=200)
pu = A.call("POST /projects/{project_id}/purchases", "POST", f"/projects/{p1}/purchases", {"item": "Арматура А500, 12 мм", "quantity": 2.5, "unit": "т", "amount": 175000, "status": "ordered", "counterparty_id": c1}, expect=201).json()["id"]
A.call("GET /purchases", "GET", "/purchases", params={"project_id": p1}, expect=200)
A.call("PATCH /purchases/{purchase_id}", "PATCH", f"/purchases/{pu}", {"status": "delivered"}, expect=200)
wb = Workbook()
ws = wb.active
ws.append(["Поставщик", "Наименование", "Кол-во", "Ед.", "Сумма"])
ws.append(["ООО Кирпичный завод", "Кирпич М150", 1000, "шт", "42000"])
xlsx = io.BytesIO()
wb.save(xlsx)
A.call("POST /projects/{project_id}/purchases/import", "POST", f"/projects/{p1}/purchases/import", files={"file": ("zakupki.xlsx", xlsx.getvalue(), "application/octet-stream")}, params={"dry_run": "true"}, expect=200)

# --- документы ---
d1 = A.call("POST /projects/{project_id}/documents", "POST", f"/projects/{p1}/documents",
            data={"title": "Счёт на кирпич № 17", "doc_type": "invoice", "number": "17", "amount": "42000", "counterparty_id": str(c1)},
            files={"file": ("schet-17.pdf", b"%PDF-1.4 test", "application/pdf")}, expect=201).json()["id"]
A.call("GET /documents", "GET", "/documents", params={"project_id": p1}, expect=200)
A.call("GET /documents/{document_id}", "GET", f"/documents/{d1}", expect=200)
A.call("POST /documents/{document_id}/versions", "POST", f"/documents/{d1}/versions", files={"file": ("schet-17-v2.pdf", b"%PDF-1.4 v2", "application/pdf")}, expect=201)
A.call("POST /documents/{document_id}/submit", "POST", f"/documents/{d1}/submit", expect=200)
A.call("POST /documents/{document_id}/decision", "POST", f"/documents/{d1}/decision", {"decision": "approved", "comment": "Оплатить на этой неделе"}, expect=200)
A.call("GET /tasks", "GET", "/tasks", expect=200)
receipt = A.call(None, "POST", f"/projects/{p1}/documents",
                 data={"title": "Чек: цемент", "doc_type": "receipt", "category": "materials", "amount": "5400"},
                 files={"file": ("chek.jpg", JPEG, "image/jpeg")}, expect=201).json()["id"]

# --- платежи и выгрузки ---
statement = "\r\n".join([
    "1CClientBankExchange", "ВерсияФормата=1.02", "Кодировка=Windows",
    "СекцияРасчСчет", "РасчСчет=40702810000000000001", "КонецРасчСчета",
    "СекцияДокумент=Платежное поручение", "Номер=601", "Дата=12.01.2026",
    "Сумма=42000.00", "ПлательщикСчет=40702810000000000001", "ДатаСписано=12.01.2026",
    "ПолучательИНН=6670000001", "Получатель1=ООО Кирпичный завод",
    "НазначениеПлатежа=Оплата по счету № 17 за кирпич", "КонецДокумента",
    "СекцияДокумент=Платежное поручение", "Номер=602", "Дата=13.01.2026",
    "Сумма=9999.00", "ПлательщикСчет=40702810000000000001", "ДатаСписано=13.01.2026",
    "ПолучательИНН=6600000777", "Получатель1=ИП Неизвестный",
    "НазначениеПлатежа=Хозяйственные расходы", "КонецДокумента",
    "КонецФайла",
]).encode("cp1251")
A.call("POST /payments/import", "POST", "/payments/import", files={"file": ("vypiska.txt", statement, "text/plain")}, expect=200)
pays = A.call("GET /payments", "GET", "/payments", expect=200).json()
loose = next(x for x in pays if x.get("document_id") is None)
A.call("PATCH /payments/{payment_id}", "PATCH", f"/payments/{loose['id']}", {"project_id": p1}, expect=200)
A.call("POST /payments/rematch", "POST", "/payments/rematch", expect=200)
A.call("GET /expenses/summary", "GET", "/expenses/summary", expect=200)
A.call("GET /dashboard", "GET", "/dashboard", expect=200)
A.call("GET /telegram/status", "GET", "/telegram/status", expect=200)

# --- воронки и сделки ---
pipes = A.call("GET /pipelines", "GET", "/pipelines", expect=200).json()
pipe_id = pipes[0]["id"]
first_stage = pipes[0]["stages"][0]["id"]
new_pipe = A.call("POST /pipelines", "POST", "/pipelines", {"name": "Дома под ключ"}, expect=201).json()["id"]
A.call("PATCH /pipelines/{pipeline_id}", "PATCH", f"/pipelines/{new_pipe}", {"name": "Дома под ключ (2026)"}, expect=200)
st = A.call("POST /pipelines/{pipeline_id}/stages", "POST", f"/pipelines/{pipe_id}/stages", {"name": "Выезд на замер", "kind": "open"}, expect=201).json()["id"]
A.call("PATCH /stages/{stage_id}", "PATCH", f"/stages/{st}", {"name": "Замер и смета"}, expect=200)
order = [s["id"] for s in A.call(None, "GET", "/pipelines").json()[0]["stages"]]
A.call("POST /pipelines/{pipeline_id}/stages/order", "POST", f"/pipelines/{pipe_id}/stages/order", {"ids": order}, expect=200)
A.call("PUT /stages/{stage_id}/automations", "PUT", f"/stages/{st}/automations", [{"action": "notify", "params": {"text": "Сделка дошла до этапа «Замер и смета»"}}, {"action": "create_tasks", "params": {"tasks": [{"title": "Выехать на замер", "assignee": "responsible", "days": 2}]}}], expect=200)
A.call("DELETE /stages/{stage_id}", "DELETE", f"/stages/{st}", expect=204)
A.call("DELETE /pipelines/{pipeline_id}", "DELETE", f"/pipelines/{new_pipe}", expect=204)

deal = A.call("POST /deals", "POST", "/deals", {"pipeline_id": pipe_id, "title": "Дом 120 м² для Анны Смирновой", "customer_name": "Анна Смирнова", "customer_phone": "+7 900 000-00-00", "amount": 6500000, "address": "Сысерть"}, expect=201).json()
A.call("GET /deals", "GET", "/deals", params={"pipeline_id": pipe_id}, expect=200)
A.call("GET /deals/{deal_id}", "GET", f"/deals/{deal['id']}", expect=200)
A.call("PATCH /deals/{deal_id}", "PATCH", f"/deals/{deal['id']}", {"amount": 6800000}, expect=200)
stages_now = A.call(None, "GET", "/pipelines").json()[0]["stages"]
A.call("POST /deals/{deal_id}/move", "POST", f"/deals/{deal['id']}/move", {"stage_id": stages_now[1]["id"]}, expect=200)
A.call("POST /deals/{deal_id}/notes", "POST", f"/deals/{deal['id']}/notes", {"text": "Клиент просит смету до пятницы"}, expect=201)
A.call("PUT /deals/{deal_id}/offer", "PUT", f"/deals/{deal['id']}/offer",
       {"items": [{"title": "Фундамент плитный", "quantity": 1, "unit": "компл", "price": 900000}, {"title": "Стены из газобетона", "quantity": 120, "unit": "м²", "price": 18000}], "note": "Цены действуют до конца месяца", "valid_until": "2026-12-31"}, expect=200)
offer = A.call("POST /deals/{deal_id}/offer/share", "POST", f"/deals/{deal['id']}/offer/share", expect=200).json()
anon.call("GET /public/offers/{token}", "GET", f"/public/offers/{offer['token']}", expect=200)
anon.call("POST /public/offers/{token}/accept", "POST", f"/public/offers/{offer['token']}/accept", {"name": "Анна", "comment": "Согласна, жду звонка"}, expect=200)
A.call("POST /deals/{deal_id}/offer/unshare", "POST", f"/deals/{deal['id']}/offer/unshare", expect=204)
A.call("GET /todos", "GET", "/todos", params={"mine": "true"}, expect=200)
todo = A.call("POST /todos", "POST", "/todos", {"title": "Позвонить заказчику", "due_date": "2026-11-05", "deal_id": deal["id"]}, expect=201).json()["id"]
A.call("PATCH /todos/{todo_id}", "PATCH", f"/todos/{todo}", {"done": True}, expect=200)
A.call("GET /analytics/funnel", "GET", "/analytics/funnel", params={"days": 90}, expect=200)
A.call("PUT /analytics/goal", "PUT", "/analytics/goal", {"month": "2026-11", "amount": 10000000}, expect=200)
A.call("GET /analytics/goal", "GET", "/analytics/goal", params={"month": "2026-11"}, expect=200)
A.call("GET /home", "GET", "/home", expect=200)
A.call("GET /search", "GET", "/search", params={"q": "кирпич"}, expect=200)
A.call("GET /counterparties/{counterparty_id}/overview", "GET", f"/counterparties/{c1}/overview", expect=200)

# --- заявки с сайта ---
settings = A.call("GET /leads/settings", "GET", "/leads/settings", expect=200).json()
key = settings["key"] if "key" in settings else settings.get("url", "").rsplit("/", 1)[-1]
lead = anon.call("POST /public/leads/{key}", "POST", f"/public/leads/{key}", {"name": "Олег", "phone": "+7 900 111-22-33", "message": "Хочу баню 6х4"}, expect=202)
A.call("POST /leads/settings/rotate", "POST", "/leads/settings/rotate", expect=200)
unsorted = A.call(None, "GET", "/deals", params={"unsorted": "true"}).json()
if unsorted:
    A.call("POST /deals/{deal_id}/accept", "POST", f"/deals/{unsorted[0]['id']}/accept", {}, expect=200)
    new_key = A.call(None, "GET", "/leads/settings").json()["key"]
    anon.call(None, "POST", f"/public/leads/{new_key}", {"name": "Спамер", "phone": "+7 900 999-99-99", "message": "ещё заявка"}, expect=202)
    again = A.call(None, "GET", "/deals", params={"unsorted": "true"}).json()
    if again:
        A.call("POST /deals/{deal_id}/reject", "POST", f"/deals/{again[0]['id']}/reject", {"reason": "Не наш регион"}, expect=204)

# --- компания, ИИ, табель ---
A.call("PUT /company", "PUT", "/company", {"phone": "+7 343 000-00-00", "email": "info@domostroy.example", "details": "ООО «ДомоСтрой», ИНН 6670000000"}, expect=200)
A.call("GET /company", "GET", "/company", expect=200)
A.call("GET /ai/status", "GET", "/ai/status", expect=200)
w1 = A.call("POST /workers", "POST", "/workers", {"name": "Олег Иванов", "position": "Плотник", "hourly_rate": 400}, expect=201).json()["id"]
A.call("GET /workers", "GET", "/workers", expect=200)
A.call("PATCH /workers/{worker_id}", "PATCH", f"/workers/{w1}", {"hourly_rate": 450}, expect=200)
A.call("PUT /timesheet", "PUT", "/timesheet", {"worker_id": w1, "project_id": p1, "work_date": "2026-01-12", "hours": 8, "note": "Опалубка"}, expect=200)
A.call("GET /timesheet", "GET", "/timesheet", params={"date_from": "2026-01-01", "date_to": "2026-01-31"}, expect=200)
A.call("GET /timesheet/summary", "GET", "/timesheet/summary", params={"month": "2026-01"}, expect=200)

# --- график, ссылка заказчика, задачи, фото, документы с визами, чат, камера ---
A.call("POST /projects/{project_id}/stages/template", "POST", f"/projects/{p2}/stages/template", expect=201)
s1 = A.call("POST /projects/{project_id}/stages", "POST", f"/projects/{p1}/stages", {"name": "Фундамент", "start_date": "2026-03-01", "end_date": "2026-03-21", "percent": 40, "note": "Залили плиту"}, expect=201).json()["id"]
A.call("GET /projects/{project_id}/stages", "GET", f"/projects/{p1}/stages", expect=200)
A.call("PATCH /work-stages/{stage_id}", "PATCH", f"/work-stages/{s1}", {"percent": 100}, expect=200)
A.call("POST /projects/{project_id}/stages/{stage_id}/shift", "POST", f"/projects/{p2}/stages/{A.call(None, 'GET', f'/projects/{p2}/stages').json()['stages'][1]['id']}/shift", {"days": 7}, expect=200)
link = A.call("POST /projects/{project_id}/customer-link", "POST", f"/projects/{p1}/customer-link", expect=200).json()
token = link["token"]

t1 = A.call("POST /projects/{project_id}/site-tasks", "POST", f"/projects/{p1}/site-tasks", {"title": "Согласовать цвет кровли", "kind": "task", "side": "customer", "due_date": "2026-04-10"}, expect=201).json()["id"]
A.call(None, "POST", f"/projects/{p1}/site-tasks", {"title": "Укрепить опалубку", "kind": "order", "side": "contractor", "note": "До заливки"}, expect=201)
A.call("GET /projects/{project_id}/site-tasks", "GET", f"/projects/{p1}/site-tasks", expect=200)
A.call("PATCH /site-tasks/{task_id}", "PATCH", f"/site-tasks/{t1}", {"done": True}, expect=200)
anon.call("POST /public/customer/{token}/tasks", "POST", f"/public/customer/{token}/tasks", {"title": "Можно сдвинуть окна левее?", "author": "Анна"}, expect=201)
t_cust = A.call(None, "POST", f"/projects/{p1}/site-tasks", {"title": "Выбрать плитку", "side": "customer"}, expect=201).json()["id"]
anon.call("POST /public/customer/{token}/tasks/{task_id}/done", "POST", f"/public/customer/{token}/tasks/{t_cust}/done", expect=200)

rep = A.call("POST /projects/{project_id}/reports", "POST", f"/projects/{p1}/reports", data={"stage_id": str(s1), "caption": "Армирование плиты"}, files={"file": ("foto.jpg", JPEG, "image/jpeg")}, expect=201).json()
A.call("GET /projects/{project_id}/reports", "GET", f"/projects/{p1}/reports", expect=200)

chain = json.dumps([{"label": "Главный инженер"}, {"label": "Заказчик", "side": "customer"}], ensure_ascii=False)
pd = A.call("POST /projects/{project_id}/proj-docs", "POST", f"/projects/{p1}/proj-docs", data={"title": "Раздел КР, фундаментная плита", "section": "КР", "chain": chain}, files={"file": ("kr.pdf", b"%PDF-1.4", "application/pdf")}, expect=201).json()
A.call("GET /projects/{project_id}/proj-docs", "GET", f"/projects/{p1}/proj-docs", expect=200)
A.call("POST /proj-docs/{doc_id}/visas/{visa_id}/decide", "POST", f"/proj-docs/{pd['id']}/visas/{pd['visas'][0]['id']}/decide", {"decision": "approved", "comment": "Узлы проверены"}, expect=200)
anon.call("POST /public/customer/{token}/docs/{doc_id}/visas/{visa_id}/decide", "POST", f"/public/customer/{token}/docs/{pd['id']}/visas/{pd['visas'][1]['id']}/decide", {"decision": "approved", "name": "Анна", "comment": "Согласовано"}, expect=200)
A.call("POST /proj-docs/{doc_id}/release", "POST", f"/proj-docs/{pd['id']}/release", expect=200)
A.call("POST /proj-docs/{doc_id}/version", "POST", f"/proj-docs/{pd['id']}/version", files={"file": ("kr-v2.pdf", b"%PDF-1.4 v2", "application/pdf")}, expect=201)

A.call("POST /projects/{project_id}/chat", "POST", f"/projects/{p1}/chat", {"body": "Завтра привезём арматуру, будьте на объекте с 9 утра"}, expect=201)
anon.call("POST /public/customer/{token}/chat", "POST", f"/public/customer/{token}/chat", {"body": "Хорошо, буду к девяти", "name": "Анна"}, expect=201)
chat = A.call("GET /projects/{project_id}/chat", "GET", f"/projects/{p1}/chat", expect=200).json()
A.call("POST /projects/{project_id}/chat/seen", "POST", f"/projects/{p1}/chat/seen", {"last_id": chat["messages"][-1]["id"]}, expect=204)
anon.call("GET /public/customer/{token}/chat", "GET", f"/public/customer/{token}/chat", params={"after": 0}, expect=200)
A.call("PUT /projects/{project_id}/camera", "PUT", f"/projects/{p1}/camera", {"url": "https://cam.example.ru/live/123", "label": "Въезд на участок", "public": True}, expect=200)
A.call("GET /projects/{project_id}/camera", "GET", f"/projects/{p1}/camera", expect=200)
A.call("GET /projects/{project_id}/activity", "GET", f"/projects/{p1}/activity", expect=200)
anon.call("GET /public/customer/{token}", "GET", f"/public/customer/{token}", expect=200)

# --- качество, деньги, склад, сметы, панель ---
A.call(None, "PATCH", f"/work-stages/{s1}", {"percent": 100}, expect=200)
tq = A.call(None, "POST", f"/projects/{p1}/site-tasks", {"title": "Залить армопояс", "assignee_id": team["id"], "requires_review": True, "priority": "high"}, expect=201).json()["id"]
A.call("POST /site-tasks/{task_id}/status", "POST", f"/site-tasks/{tq}/status", {"status": "in_progress"}, expect=200)
A.call("GET /notifications", "GET", "/notifications", params={"unread": "true", "limit": 20}, expect=200)
A.call("POST /notifications/read", "POST", "/notifications/read", {"all": True}, expect=204)
insp = A.call("POST /projects/{project_id}/inspections", "POST", f"/projects/{p1}/inspections", {"stage_id": s1, "notes": "Плита готова"}, expect=201).json()["id"]
A.call("GET /projects/{project_id}/inspections", "GET", f"/projects/{p1}/inspections", expect=200)
A.call("POST /inspections/{inspection_id}/result", "POST", f"/inspections/{insp}/result", {"result": "failed", "notes": "Есть трещина", "fix_by": "2026-04-10", "remarks": [{"text": "Трещина в углу плиты"}]}, expect=200)
rem = A.call(None, "GET", f"/projects/{p1}/site-tasks", expect=200).json()
for task in rem:
    if task["title"].startswith("Исправить замечание"):
        A.call(None, "POST", f"/site-tasks/{task['id']}/status", {"status": "done"}, expect=200)
A.call("POST /inspections/{inspection_id}/reinspect", "POST", f"/inspections/{insp}/reinspect", {}, expect=201)
A.call("PUT /projects/{project_id}/budget", "PUT", f"/projects/{p1}/budget", {"contract_value": 4500000, "lines": [{"category": "materials", "planned": 2000000}, {"category": "labor", "planned": 900000}]}, expect=200)
pi = A.call("POST /projects/{project_id}/plan-items", "POST", f"/projects/{p1}/plan-items", {"title": "Аванс 30%", "due_date": "2026-03-10", "amount": 1350000}, expect=201).json()["id"]
A.call("PATCH /plan-items/{item_id}", "PATCH", f"/plan-items/{pi}", {"note": "По счёту 1"}, expect=200)
A.call("POST /plan-items/{item_id}/receive", "POST", f"/plan-items/{pi}/receive", {"amount": 1000000}, expect=200)
A.call("GET /projects/{project_id}/finance", "GET", f"/projects/{p1}/finance", expect=200)
pi2 = A.call(None, "POST", f"/projects/{p1}/plan-items", {"title": "Второй платёж", "due_date": "2026-06-10", "amount": 500000}, expect=201).json()["id"]
A.call("DELETE /plan-items/{item_id}", "DELETE", f"/plan-items/{pi2}", expect=204)
mat = A.call("POST /materials", "POST", "/materials", {"name": "Цемент М500", "unit": "меш", "min_stock": 50}, expect=201).json()["id"]
A.call("PATCH /materials/{material_id}", "PATCH", f"/materials/{mat}", {"min_stock": 40}, expect=200)
A.call("POST /materials/{material_id}/movements", "POST", f"/materials/{mat}/movements", {"kind": "in", "quantity": 100, "price": 420, "doc_number": "Н-15"}, expect=201)
A.call("GET /materials", "GET", "/materials", expect=200)
A.call("GET /materials/{material_id}/movements", "GET", f"/materials/{mat}/movements", expect=200)
rq = A.call("POST /projects/{project_id}/material-requests", "POST", f"/projects/{p1}/material-requests", {"material_id": mat, "quantity": 30, "unit": "меш", "needed_by": "2026-04-01", "reason": "Армопояс"}, expect=201).json()["id"]
A.call("GET /projects/{project_id}/material-requests", "GET", f"/projects/{p1}/material-requests", expect=200)
A.call("GET /material-requests", "GET", "/material-requests", expect=200)
A.call("POST /material-requests/{request_id}/issue", "POST", f"/material-requests/{rq}/issue", {}, expect=200)
rq2 = A.call(None, "POST", f"/projects/{p1}/material-requests", {"material_id": mat, "quantity": 200, "unit": "меш"}, expect=201).json()["id"]
A.call("POST /material-requests/{request_id}/issue", "POST", f"/material-requests/{rq2}/issue", {"quantity": 10}, expect=200)
buy = A.call("POST /material-requests/{request_id}/to-purchase", "POST", f"/material-requests/{rq2}/to-purchase", expect=200).json()
rq3 = A.call(None, "POST", f"/projects/{p1}/material-requests", {"item": "Саморезы", "quantity": 5, "unit": "кг"}, expect=201).json()["id"]
A.call("POST /material-requests/{request_id}/cancel", "POST", f"/material-requests/{rq3}/cancel", expect=200)
A.call("POST /purchases/{purchase_id}/receive", "POST", f"/purchases/{buy.get('purchase_id') or buy.get('id')}/receive", {"price": 430}, expect=201)
A.call("GET /projects/{project_id}/materials", "GET", f"/projects/{p1}/materials", expect=200)
est = A.call("POST /projects/{project_id}/estimates", "POST", f"/projects/{p1}/estimates", {"title": "Коробка дома", "markup_pct": 10, "discount_pct": 5, "items": [{"section": "materials", "title": "Бетон В25", "quantity": 40, "unit": "м3", "price": 5200, "material_id": mat}, {"section": "work", "title": "Монтаж опалубки", "quantity": 1, "unit": "компл", "price": 180000}]}, expect=201).json()["id"]
A.call("GET /projects/{project_id}/estimates", "GET", f"/projects/{p1}/estimates", expect=200)
A.call("GET /estimates/{estimate_id}", "GET", f"/estimates/{est}", expect=200)
A.call("PUT /estimates/{estimate_id}", "PUT", f"/estimates/{est}", {"note": "Первая версия"}, expect=200)
A.call("POST /estimates/{estimate_id}/approve", "POST", f"/estimates/{est}/approve", expect=200)
A.call("POST /estimates/{estimate_id}/apply-budget", "POST", f"/estimates/{est}/apply-budget", {"set_contract_value": False}, expect=200)
est2 = A.call("POST /estimates/{estimate_id}/new-version", "POST", f"/estimates/{est}/new-version", expect=201).json()["id"]
A.call("PUT /estimates/{estimate_id}", "PUT", f"/estimates/{est2}", {"items": [{"section": "materials", "title": "Бетон В25", "quantity": 45, "unit": "м3", "price": 5200}, {"section": "transport", "title": "Доставка бетона", "quantity": 5, "unit": "рейс", "price": 7000}]}, expect=200)
A.call("GET /estimates/compare", "GET", "/estimates/compare", params={"a": est, "b": est2}, expect=200)
A.call("DELETE /estimates/{estimate_id}", "DELETE", f"/estimates/{est2}", expect=204)
A.call("GET /portfolio", "GET", "/portfolio", expect=200)
A.call("GET /portfolio/workload", "GET", "/portfolio/workload", expect=200)
# --- удаление, корзина, журнал ---
A.call("DELETE /deals/{item_id}", "DELETE", f"/deals/{deal['id']}", expect=204)
A.call("DELETE /purchases/{item_id}", "DELETE", f"/purchases/{pu}", expect=204)
A.call("DELETE /documents/{item_id}", "DELETE", f"/documents/{receipt}", expect=204)
A.call("DELETE /contracts/{item_id}", "DELETE", f"/contracts/{k1}", expect=204)
A.call("DELETE /counterparties/{item_id}", "DELETE", f"/counterparties/{c1}", expect=204)
A.call("DELETE /telegram/link", "DELETE", "/telegram/link", expect=204)
A.call("GET /trash", "GET", "/trash", expect=200)
A.call("POST /trash/{kind}/{item_id}/restore", "POST", f"/trash/deals/{deal['id']}/restore", expect=204)
A.call("GET /audit", "GET", "/audit", params={"limit": 5}, expect=200)
A.call("DELETE /proj-docs/{doc_id}", "DELETE", f"/proj-docs/{pd['id']}", expect=204)
A.call("DELETE /reports/{report_id}", "DELETE", f"/reports/{rep['id']}", expect=204)
A.call("DELETE /site-tasks/{task_id}", "DELETE", f"/site-tasks/{t_cust}", expect=204)
s_extra = A.call(None, "POST", f"/projects/{p1}/stages", {"name": "Благоустройство"}, expect=201).json()["id"]
A.call("DELETE /work-stages/{stage_id}", "DELETE", f"/work-stages/{s_extra}", expect=204)
A.call("DELETE /projects/{project_id}/customer-link", "DELETE", f"/projects/{p1}/customer-link", expect=204)
A.call("POST /demo", "POST", "/demo", expect=200)
A.call("DELETE /demo", "DELETE", "/demo", expect=204)
A.call("POST /auth/password", "POST", "/auth/password", {"old_password": PASSWORD, "new_password": "Drugoj-Parol-2027"}, expect=204)

C = Client()
C.call(None, "POST", "/auth/login", {"email": "owner@example.com", "password": "Drugoj-Parol-2027"}, expect=200)
C.call("POST /auth/logout-all", "POST", "/auth/logout-all", expect=204)
B.call("POST /auth/logout", "POST", "/auth/logout", expect=204)

# Адреса, которые нельзя прогнать в пустой тестовой среде (нужен бот, почта или ключ ИИ). Форма ответа взята из кода.
examples["POST /telegram/link"] = {"status": 200, "response": {"link": "https://t.me/stroy_bot?start=Xk2b9TqLw0pVnA7rYc3dEg"}, "note": "Форма ответа взята из кода: на тестовом сервере бот не настроен."}

OUT.write_text(json.dumps(dict(sorted(examples.items())), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("записано примеров:", len(examples), "->", OUT)
tmp.cleanup()
