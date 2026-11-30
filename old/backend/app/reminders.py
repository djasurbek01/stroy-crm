"""Ежедневная сводка по срокам: кому что просрочено и что горит сегодня или завтра.

Запуск раз в день из cron: python -m app.reminders

Помимо сводки в Telegram здесь работают правила автоматизации (run_rules): напоминания и эскалация внутри системы.
Каждое правило пишет уведомление с ключом дедупликации, поэтому повторный запуск в тот же день ничего не дублирует.
"""
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import notify, telegram
from .db import SessionLocal
from .doc_models import OPEN_STATUSES, Document
from .models import Project, User
from .mgmt_models import MaterialRequest, PaymentPlanItem
from .ops_models import Inspection
from .site_models import SiteTask, WorkStage


def build_digest(db: Session, today: date | None = None) -> dict[int, str]:
    today = today or date.today()
    soon = today + timedelta(days=1)
    docs = db.scalars(
        select(Document).where(
            Document.assignee_id.is_not(None),
            Document.status.in_(OPEN_STATUSES),
            Document.due_date.is_not(None),
            Document.due_date <= soon,
        )
    ).all()
    overdue: dict[int, list[str]] = defaultdict(list)
    upcoming: dict[int, list[str]] = defaultdict(list)
    for doc in docs:
        (overdue if doc.due_date < today else upcoming)[doc.assignee_id].append(doc.title)

    result: dict[int, str] = {}
    for user_id in set(overdue) | set(upcoming):
        user = db.get(User, user_id)
        if user is None or not user.telegram_chat_id:
            continue
        lines = ["Сводка по документам:"]
        if overdue[user_id]:
            lines.append("Просрочено:")
            lines += [f"• {t}" for t in overdue[user_id]]
        if upcoming[user_id]:
            lines.append("Срок сегодня или завтра:")
            lines += [f"• {t}" for t in upcoming[user_id]]
        result[user_id] = "\n".join(lines)
    return result


def _project_names(db: Session) -> dict[int, tuple[str, int]]:
    return {p.id: (p.name, p.organization_id) for p in db.scalars(select(Project))}


def rules_tasks(db: Session, today: date) -> int:
    """Задачи: напоминание исполнителю перед сроком; при просрочке исполнителю каждый день, руководителям один раз,
    критичная просроченная задача уходит ещё и владельцу."""
    created = 0
    names = _project_names(db)
    soon = today + timedelta(days=1)
    tasks = db.scalars(select(SiteTask).where(SiteTask.done_at.is_(None), SiteTask.due_date.is_not(None), SiteTask.due_date <= soon)).all()
    for task in tasks:
        project, org = names.get(task.project_id, ("", task.organization_id))
        link = f"#/project/{task.project_id}/tasks"
        who = [task.assignee_id]
        if task.due_date >= today:
            created += notify.push(db, org, who, f"Срок задачи скоро: «{task.title}» ({project}) до {task.due_date.strftime('%d.%m')}",
                                   project_id=task.project_id, link=link, dedupe=f"task-soon:{task.id}:{task.due_date}")
            continue
        late = (today - task.due_date).days
        text = f"Задача просрочена на {late} дн.: «{task.title}» ({project})"
        created += notify.push(db, org, who, text, project_id=task.project_id, link=link, dedupe=f"task-late:{task.id}:{today}")
        created += notify.push(db, org, notify.people(db, org, ("owner", "pm")), text, project_id=task.project_id, link=link, dedupe=f"task-late-mgr:{task.id}")
        if task.priority == "critical":
            created += notify.push(db, org, notify.people(db, org, ("owner",)), f"Критичная задача просрочена: «{task.title}» ({project})",
                                   project_id=task.project_id, link=link, dedupe=f"task-critical:{task.id}")
    return created


def rules_stages(db: Session, today: date) -> int:
    """Этапы графика: просрочен и не указана причина, руководитель проекта и ответственный получают напоминание."""
    created = 0
    names = _project_names(db)
    stages = db.scalars(select(WorkStage).where(WorkStage.percent < 100, WorkStage.end_date.is_not(None), WorkStage.end_date < today)).all()
    for stage in stages:
        project, org = names.get(stage.project_id, ("", stage.organization_id))
        late = (today - stage.end_date).days
        who = notify.people(db, org, ("owner", "pm")) | {stage.responsible_id}
        tail = " Укажите причину задержки." if not stage.delay_reason else f" Причина: {stage.delay_reason}"
        created += notify.push(db, org, who, f"Этап «{stage.name}» отстаёт на {late} дн. ({project}).{tail}",
                               project_id=stage.project_id, link=f"#/project/{stage.project_id}/schedule", dedupe=f"stage-late:{stage.id}:{stage.end_date}")
    return created


def rules_inspections(db: Session, today: date) -> int:
    """Приёмка ждёт больше двух дней: напомнить тем, кто её проводит."""
    created = 0
    names = _project_names(db)
    for item in db.scalars(select(Inspection).where(Inspection.status == "requested")):
        if item.created_at is None or (today - item.created_at.date()).days < 2:
            continue
        project, org = names.get(item.project_id, ("", item.organization_id))
        stage = db.get(WorkStage, item.stage_id)
        created += notify.push(db, org, notify.people(db, org, ("owner", "pm")), f"Приёмка этапа «{stage.name if stage else ''}» ждёт уже больше двух дней ({project})",
                               project_id=item.project_id, link=f"#/project/{item.project_id}/quality", dedupe=f"insp-wait:{item.id}")
    return created


def rules_payments(db: Session, today: date) -> int:
    """Платежи заказчика: за три дня до срока напомнить, при просрочке бухгалтеру, владельцу и менеджеру по продажам (связаться с заказчиком)."""
    created = 0
    names = _project_names(db)
    soon = today + timedelta(days=3)
    for item in db.scalars(select(PaymentPlanItem).where(PaymentPlanItem.due_date <= soon)):
        if item.received >= item.amount:
            continue
        project, org = names.get(item.project_id, ("", item.organization_id))
        left = f"{float(item.amount - item.received):,.0f}".replace(",", " ")
        link = f"#/project/{item.project_id}/finance"
        if item.due_date >= today:
            created += notify.push(db, org, notify.people(db, org, ("owner", "accountant")), f"Скоро платёж заказчика «{item.title}» ({project}): {left} ₽ до {item.due_date.strftime('%d.%m')}",
                                   project_id=item.project_id, link=link, dedupe=f"pay-soon:{item.id}:{item.due_date}")
        else:
            late = (today - item.due_date).days
            created += notify.push(db, org, notify.people(db, org, ("owner", "accountant", "manager")), f"Платёж заказчика просрочен на {late} дн.: «{item.title}» ({project}), не получено {left} ₽. Свяжитесь с заказчиком",
                                   project_id=item.project_id, link=link, dedupe=f"pay-late:{item.id}:{item.due_date}")
    return created


def rules_materials(db: Session, today: date) -> int:
    """Заявки на материалы: срок прошёл, а материал не выдан и не заказан до конца."""
    created = 0
    names = _project_names(db)
    for req in db.scalars(select(MaterialRequest).where(MaterialRequest.status.in_(("new", "partial", "purchase")), MaterialRequest.needed_by.is_not(None), MaterialRequest.needed_by < today)):
        project, org = names.get(req.project_id, ("", req.organization_id))
        created += notify.push(db, org, notify.people(db, org, ("owner", "storekeeper", "buyer", "pm")), f"Материал нужен был к {req.needed_by.strftime('%d.%m')}, но не выдан: {req.item} ({project})",
                               project_id=req.project_id, link="#/warehouse", dedupe=f"req-late:{req.id}")
    return created


RULES = [rules_tasks, rules_stages, rules_inspections, rules_payments, rules_materials]


def run_rules(db: Session, today: date | None = None) -> int:
    """Все правила автоматизации. Возвращает, сколько уведомлений создано. Коммит делает вызывающий код."""
    today = today or date.today()
    return sum(rule(db, today) for rule in RULES)


def main() -> None:
    """Ставит сводки в очередь; рассылает их процесс telegram_poll. Заодно запускает правила автоматизации."""
    with SessionLocal() as db:
        created = run_rules(db)
        db.commit()
        print(f"Создано уведомлений по правилам: {created}")
        digest = build_digest(db)
        for user_id, text in digest.items():
            user = db.get(User, user_id)
            telegram.enqueue(db, user.telegram_chat_id, text)
        db.commit()
        print(f"В очередь поставлено сводок: {len(digest)}")


if __name__ == "__main__":
    main()
