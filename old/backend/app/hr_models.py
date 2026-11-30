from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Worker(Base):
    """Человек, которому платят за часы работы. Не обязательно пользователь системы."""

    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[str] = mapped_column(String(100), default="", server_default="")
    hourly_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0, server_default="0")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TimeEntry(Base):
    """Сколько часов человек отработал на объекте в этот день. Ставка запоминается в записи:
    если ставку потом изменят, уже отработанные дни не пересчитываются."""

    __tablename__ = "time_entries"
    __table_args__ = (UniqueConstraint("worker_id", "project_id", "work_date", name="uq_time_worker_project_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    worker_id: Mapped[int] = mapped_column(ForeignKey("workers.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    rate: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0, server_default="0")
    note: Mapped[str] = mapped_column(String(300), default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
