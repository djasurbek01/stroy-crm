from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WorkStage(Base):
    """Крупный этап строительства объекта (фундамент, стены, кровля). Из них строится график работ,
    а процент готовности виден заказчику по ссылке."""

    __tablename__ = "work_stages"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    percent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    depends_on_id: Mapped[int | None] = mapped_column(ForeignKey("work_stages.id"), nullable=True)
    delay_reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # этап принят проверкой
    responsible_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SiteTask(Base):
    """Общая задача или предписание по объекту. Видна и подрядчику, и заказчику.
    side: кто должен сделать (contractor или customer). source: кто завёл (staff или customer)."""

    __tablename__ = "site_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="task", server_default="task")
    side: Mapped[str] = mapped_column(String(12), default="contractor", server_default="contractor")
    source: Mapped[str] = mapped_column(String(10), default="staff", server_default="staff")
    title: Mapped[str] = mapped_column(String(300))
    note: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    author: Mapped[str] = mapped_column(String(120), default="", server_default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    # ход выполнения: new, in_progress, waiting_materials, in_review, done, rejected
    status: Mapped[str] = mapped_column(String(18), default="new", server_default="new")
    priority: Mapped[str] = mapped_column(String(8), default="normal", server_default="normal")  # low, normal, high, critical
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="", server_default="")  # почему ждёт материалов или возвращена
    requires_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    stage_id: Mapped[int | None] = mapped_column(ForeignKey("work_stages.id"), nullable=True)


class SiteReport(Base):
    """Фото или короткое видео с объекта, привязанное к этапу. Заказчик видит их по своей ссылке."""

    __tablename__ = "site_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    stage_id: Mapped[int | None] = mapped_column(ForeignKey("work_stages.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # photo или video
    path: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    caption: Mapped[str] = mapped_column(String(300), default="", server_default="")
    author: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ProjectDoc(Base):
    """Проектная документация объекта: файл, версия, цепочка виз и передача в работу."""

    __tablename__ = "project_docs"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    section: Mapped[str] = mapped_column(String(60), default="", server_default="")
    filename: Mapped[str] = mapped_column(String(300))
    path: Mapped[str] = mapped_column(String(400))
    size: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(12), default="on_review", server_default="on_review")  # on_review, approved, rejected, in_work
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    released_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class DocVisa(Base):
    """Одна виза в цепочке. Идёт по порядку: следующая открывается, когда предыдущая подписана.
    side: staff (сотрудник, user_id) или customer (заказчик по ссылке). version: к какой версии файла относится."""

    __tablename__ = "doc_visas"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("project_docs.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    label: Mapped[str] = mapped_column(String(120))
    side: Mapped[str] = mapped_column(String(10), default="staff", server_default="staff")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decision: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")  # pending, approved, rejected
    comment: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    decided_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ChatMessage(Base):
    """Сообщение в чате объекта: пишут сотрудники подрядчика и заказчик (по своей ссылке)."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    side: Mapped[str] = mapped_column(String(10), default="staff", server_default="staff")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    author: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ChatSeen(Base):
    """До какого сообщения сотрудник дочитал чат объекта (для отметки «новые»)."""

    __tablename__ = "chat_seen"
    __table_args__ = (UniqueConstraint("user_id", "project_id", name="uq_chat_seen_user_project"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    last_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ActivityEvent(Base):
    """Лента событий объекта: что и кто сделал. Видна и заказчику."""

    __tablename__ = "activity_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(String(300))
    actor: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
