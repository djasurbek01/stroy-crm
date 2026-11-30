"""Воронки: шаблон по умолчанию и автоматические действия на этапах."""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, config, telegram
from .biz_models import Contract
from .crm_models import Deal, DealEvent, Pipeline, Stage, StageAutomation, Todo
from .models import Organization, Project, User

DEFAULT_STAGES = [
    ("Заявка", "open"),
    ("Замер или осмотр", "open"),
    ("Смета и КП", "open"),
    ("Договор подписан", "open"),
    ("Объект в работе", "open"),
    ("Сдача", "open"),
    ("Оплачено", "won"),
    ("Отказ", "lost"),
]
SIGNED_STAGE = "Договор подписан"


def ensure_default(db: Session, org_id: int) -> None:
    """Создаёт воронку «Продажи», если у организации ещё нет ни одной."""
    if db.scalar(select(func.count()).select_from(Pipeline).where(Pipeline.organization_id == org_id)):
        return
    with audit.paused(db):
        _create_default(db, org_id)


def _create_default(db: Session, org_id: int) -> None:
    pipeline = Pipeline(organization_id=org_id, name="Продажи", position=0)
    db.add(pipeline)
    db.flush()
    for position, (name, kind) in enumerate(DEFAULT_STAGES):
        stage = Stage(organization_id=org_id, pipeline_id=pipeline.id, name=name, position=position, kind=kind)
        db.add(stage)
        db.flush()
        if name == SIGNED_STAGE:
            db.add_all(
                [
                    StageAutomation(organization_id=org_id, stage_id=stage.id, action="create_project", params={}),
                    StageAutomation(
                        organization_id=org_id,
                        stage_id=stage.id,
                        action="create_tasks",
                        params={
                            "tasks": [
                                {"title": "Собрать пакет документов по объекту", "assignee": "responsible", "days": 2},
                                {"title": "Составить список закупок", "assignee": "responsible", "days": 3},
                            ]
                        },
                    ),
                    StageAutomation(
                        organization_id=org_id,
                        stage_id=stage.id,
                        action="notify",
                        params={"text": "Договор подписан: {deal}, {amount} ₽"},
                    ),
                ]
            )
    db.commit()


def event(
    db: Session,
    deal: Deal,
    kind: str,
    text: str,
    user_id: int | None = None,
    from_stage_id: int | None = None,
    to_stage_id: int | None = None,
) -> None:
    db.add(
        DealEvent(
            organization_id=deal.organization_id,
            deal_id=deal.id,
            user_id=user_id,
            kind=kind,
            text=text,
            from_stage_id=from_stage_id,
            to_stage_id=to_stage_id,
        )
    )


def _fill(template: str, deal: Deal, client_name: str) -> str:
    amount = f"{float(deal.amount):,.0f}".replace(",", " ")
    return template.replace("{deal}", deal.title).replace("{amount}", amount).replace("{client}", client_name)


def _create_project(db: Session, deal: Deal) -> None:
    if deal.project_id:
        event(db, deal, "automation", "Объект уже создан раньше, второй не создаём")
        return
    org = db.get(Organization, deal.organization_id)
    limit = config.PLAN_LIMITS[org.plan]["projects"]
    count = db.scalar(
        select(func.count())
        .select_from(Project)
        .where(Project.organization_id == org.id, Project.is_demo.is_(False))
    )
    if count >= limit:
        event(db, deal, "automation", f"Объект не создан: на вашем пакете можно вести до {limit} объектов")
        return
    project = Project(
        organization_id=org.id,
        name=deal.title[:200],
        address=deal.address,
        status="in_progress",
        start_date=date.today(),
        is_demo=deal.is_demo,
    )
    db.add(project)
    db.flush()
    db.add(
        Contract(
            organization_id=org.id,
            project_id=project.id,
            counterparty_id=deal.counterparty_id,
            title=f"Договор: {deal.title}"[:300],
            amount=deal.amount or Decimal(0),
            status="signed",
        )
    )
    deal.project_id = project.id
    event(db, deal, "automation", f"Создан объект «{project.name}» и договор на {float(deal.amount):,.0f} ₽".replace(",", " "))


def _create_tasks(db: Session, deal: Deal, actor: User, tasks: list[dict]) -> None:
    owner = db.scalar(
        select(User).where(User.organization_id == deal.organization_id, User.role == "owner").order_by(User.id)
    )
    created = 0
    for item in tasks:
        who = item["assignee"]
        if who == "responsible":
            assignee_id = deal.responsible_id or actor.id
        elif who == "owner":
            assignee_id = owner.id if owner else actor.id
        else:
            member = db.get(User, who)
            assignee_id = member.id if member and member.organization_id == deal.organization_id else None
            if assignee_id is None:
                continue
        db.add(
            Todo(
                organization_id=deal.organization_id,
                title=item["title"],
                assignee_id=assignee_id,
                due_date=date.today() + timedelta(days=item["days"]),
                deal_id=deal.id,
                project_id=deal.project_id,
                created_by=actor.id,
            )
        )
        created += 1
    event(db, deal, "automation", f"Поставлено задач: {created}")


def _notify(db: Session, deal: Deal, text: str, client_name: str) -> None:
    team = db.scalars(select(User.id).where(User.organization_id == deal.organization_id)).all()
    telegram.notify_users(db, team, _fill(text, deal, client_name))
    event(db, deal, "automation", "Команде отправлено уведомление в Telegram" if telegram.enabled() else "Уведомление команде: Telegram не подключён")


def run_automations(db: Session, deal: Deal, stage: Stage, actor: User) -> None:
    """Выполняет действия этапа по порядку. Сбой одного действия не мешает остальным."""
    automations = db.scalars(
        select(StageAutomation).where(StageAutomation.stage_id == stage.id).order_by(StageAutomation.id)
    ).all()
    if not automations:
        return
    client_name = ""
    if deal.counterparty_id:
        from .models import Counterparty

        party = db.get(Counterparty, deal.counterparty_id)
        client_name = party.name if party else ""
    # объект создаём раньше задач, чтобы задачи сразу привязались к нему
    order = {"create_project": 0, "create_tasks": 1, "notify": 2}
    for auto in sorted(automations, key=lambda a: (order.get(a.action, 9), a.id)):
        try:
            if auto.action == "create_project":
                _create_project(db, deal)
            elif auto.action == "create_tasks":
                _create_tasks(db, deal, actor, auto.params.get("tasks", []))
            elif auto.action == "notify":
                _notify(db, deal, auto.params.get("text", ""), client_name)
        except Exception as exc:  # одно сломанное действие не должно ронять перемещение сделки
            event(db, deal, "automation", f"Действие «{auto.action}» не выполнено: {type(exc).__name__}")
