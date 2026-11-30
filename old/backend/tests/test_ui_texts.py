"""Каждый код ошибки, который может вернуть сервер, должен иметь понятный текст в интерфейсе."""
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parent.parent / "app"
# Коды, которые сервер собирает из переменных, а не пишет в detail="..." буквами
DYNAMIC = {"ai_file_type", "ai_unavailable", "ai_bad_answer", "file_empty", "file_too_large", "ai_not_configured", "bad_origin"}  # bad_origin отдаёт web.py словарём


def server_codes() -> set[str]:
    codes = set(DYNAMIC)
    for path in APP.rglob("*.py"):
        codes |= set(re.findall(r'detail\s*=\s*"([a-z0-9_]+)"', path.read_text(encoding="utf-8")))
    return codes


def ui_codes() -> set[str]:
    text = (APP / "static" / "js" / "labels.js").read_text(encoding="utf-8")
    return set(re.findall(r"^\s+([a-z0-9_]+):\s*'", text, re.M))


def test_every_server_error_has_a_human_message():
    missing = sorted(server_codes() - ui_codes() - {"validation", "network", "error"})
    assert missing == [], f"Нет текста для человека у кодов: {missing}. Добавьте их в js/labels.js"


def test_no_dead_messages_for_codes_the_server_never_sends():
    ours = {"network", "validation"}  # их порождает сам интерфейс
    dead = sorted(ui_codes() - server_codes() - ours - {"error"} - ROLE_AND_STATUS_KEYS)
    assert dead == [], f"Тексты для кодов, которых сервер не отправляет: {dead}"


# ключи в labels.js, которые не ошибки (названия ролей, статусов и т.п.)
ROLE_AND_STATUS_KEYS = {
    "owner", "manager", "foreman", "buyer", "accountant", "start", "business", "paid", "partial", "unpaid", "draft", "in_review",
    "signed", "rejected", "review", "closed", "request", "ordered", "delivered", "planning", "in_progress", "done", "contract",
    "invoice", "act", "waybill", "drawing", "letter", "other",
    "receipt", "materials", "tools", "fuel", "labor", "transport", "subcontract", "equipment", "pm", "storekeeper", "warranty", "archived",
}
