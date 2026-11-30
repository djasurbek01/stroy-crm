"""Модели управленческого слоя: уведомления, проверки качества, финансы объекта, материалы, сметы."""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Notification(Base):
    """Уведомление внутри системы («колокольчик»). dedupe_key не даёт слать одно и то же напоминание дважды."""

    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("user_id", "dedupe_key", name="uq_notification_user_dedupe"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    text: Mapped[str] = mapped_column(String(300))
    link: Mapped[str] = mapped_column(String(200), default="", server_default="")
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Inspection(Base):
    """Проверка (приёмка) этапа. requested: ждёт проверки, passed: этап принят, failed: есть замечания."""

    __tablename__ = "inspections"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("work_stages.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="requested", server_default="requested")
    requested_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    inspector: Mapped[str] = mapped_column(String(120), default="", server_default="")
    scheduled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    fix_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("inspections.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class InspectionRemark(Base):
    """Замечание по проверке. На каждое замечание создаётся задача на исправление (task_id)."""

    __tablename__ = "inspection_remarks"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("inspections.id"), index=True)
    text: Mapped[str] = mapped_column(String(500))
    report_id: Mapped[int | None] = mapped_column(ForeignKey("site_reports.id"), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("site_tasks.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
