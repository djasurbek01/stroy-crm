"""Права по ролям. Сервер решает, что можно, интерфейс только прячет лишние кнопки."""
from fastapi import Depends, HTTPException

from .deps import current_user
from .models import User

ROLES = ("owner", "manager", "foreman", "buyer", "accountant", "pm", "storekeeper")
ROLE_NAMES = {
    "owner": "Владелец",
    "manager": "Менеджер по продажам",
    "foreman": "Прораб",
    "buyer": "Снабженец",
    "accountant": "Бухгалтер",
    "pm": "Руководитель проекта",
    "storekeeper": "Кладовщик",
}

CAPS: dict[str, tuple[str, ...]] = {
    "deals.write": ("owner", "manager"),
    "leads.manage": ("owner", "manager"),
    "pipelines.admin": ("owner",),
    "contacts.write": ("owner", "manager", "buyer", "accountant"),
    "projects.write": ("owner", "pm"),
    "contracts.write": ("owner", "buyer"),
    "purchases.write": ("owner", "buyer", "foreman", "pm"),
    "documents.write": ("owner", "manager", "foreman", "buyer", "accountant", "pm", "storekeeper"),
    "money.read": ("owner", "accountant"),
    "money.write": ("owner", "accountant"),
    "analytics.read": ("owner", "manager"),
    "goal.write": ("owner",),
    "team.manage": ("owner",),
    "demo.manage": ("owner",),
    "audit.read": ("owner",),
    "trash.manage": ("owner",),
    "settings.manage": ("owner",),
    "ai.use": ("owner", "manager", "buyer", "accountant"),
    "timesheet.read": ("owner", "foreman", "accountant", "pm"),
    "timesheet.write": ("owner", "foreman", "pm"),
    "payroll.read": ("owner", "accountant"),
    "payroll.write": ("owner", "accountant"),
    "stages.read": ROLES,
    "stages.write": ("owner", "foreman", "pm"),
    "sitetasks.read": ROLES,
    "sitetasks.write": ("owner", "foreman", "pm"),
    "reports.read": ROLES,
    "reports.write": ("owner", "foreman", "pm"),
    "pdocs.read": ROLES,
    "pdocs.write": ("owner", "foreman", "pm"),
    "chat.read": ROLES,
    "chat.write": ROLES,
    "feed.read": ROLES,
    "camera.read": ROLES,
    "camera.write": ("owner", "foreman", "pm"),
    # проверка задач и приёмка этапов
    "tasks.review": ("owner", "pm"),
    "inspections.read": ROLES,
    "inspections.request": ("owner", "pm", "foreman"),
    "inspections.perform": ("owner", "pm"),
    # панель руководителя и финансы объекта
    "portfolio.read": ("owner", "pm", "accountant"),
    "finance.read": ("owner", "accountant", "pm"),
    "finance.write": ("owner", "accountant"),
    "budget.write": ("owner", "pm"),
    # материалы и склад
    "materials.read": ROLES,
    "materials.write": ("owner", "storekeeper", "buyer"),
    "materials.request": ("owner", "pm", "foreman"),
    "materials.issue": ("owner", "storekeeper"),
    # сметы
    "estimates.read": ("owner", "pm", "manager", "accountant", "buyer"),
    "estimates.write": ("owner", "pm"),
    "estimates.approve": ("owner",),
}


def can(role: str, cap: str) -> bool:
    return role in CAPS[cap]


def caps_for(role: str) -> list[str]:
    return sorted(cap for cap, roles in CAPS.items() if role in roles)


def require(cap: str):
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in CAPS[cap]:
            raise HTTPException(status_code=403, detail="forbidden")
        return user

    dependency.cap = cap  # по этому признаку тест находит все защищённые маршруты
    return dependency
