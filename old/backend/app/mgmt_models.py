"""Модели управления стройкой: график платежей и бюджет объекта, материалы и склад, сметы."""
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PaymentPlanItem(Base):
    """Платёж заказчика по графику из договора. received: сколько уже поступило."""

    __tablename__ = "payment_plan_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    due_date: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    received: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(300), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class BudgetLine(Base):
    """Плановые расходы объекта по статье: materials, labor, subcontract, equipment, transport, other."""

    __tablename__ = "budget_lines"
    __table_args__ = (UniqueConstraint("project_id", "category", name="uq_budget_project_category"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str] = mapped_column(String(16))
    planned: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)


class Material(Base):
    """Материал в справочнике склада. min_stock: ниже этого остатка приходит предупреждение."""

    __tablename__ = "materials"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_material_org_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(30), default="шт", server_default="шт")
    min_stock: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0, server_default="0")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class MaterialRequest(Base):
    """Заявка на материалы с объекта. status: new, partial, issued, purchase (нужна закупка), cancelled."""

    __tablename__ = "material_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    material_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id"), nullable=True)
    item: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit: Mapped[str] = mapped_column(String(30), default="", server_default="")
    issued: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=0, server_default="0")
    needed_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    status: Mapped[str] = mapped_column(String(10), default="new", server_default="new")
    purchase_id: Mapped[int | None] = mapped_column(ForeignKey("purchases.id"), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class StockMovement(Base):
    """Движение материала: in приход, out выдача на объект, writeoff списание. price: цена за единицу."""

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), nullable=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("material_requests.id"), nullable=True)
    purchase_id: Mapped[int | None] = mapped_column(ForeignKey("purchases.id"), nullable=True)
    doc_number: Mapped[str] = mapped_column(String(50), default="", server_default="")
    note: Mapped[str] = mapped_column(String(300), default="", server_default="")
    moved_on: Mapped[date] = mapped_column(Date, index=True)
    created_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Estimate(Base):
    """Смета. Версии одной сметы (одинаковое название) хранятся отдельными записями; утверждённая заменяет прежнюю."""

    __tablename__ = "estimates"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(10), default="draft", server_default="draft")  # draft, approved, archived
    markup_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0, server_default="0")
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0, server_default="0")
    extra: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    note: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("estimates.id"), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="", server_default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class EstimateItem(Base):
    __tablename__ = "estimate_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    estimate_id: Mapped[int] = mapped_column(ForeignKey("estimates.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    section: Mapped[str] = mapped_column(String(16))  # materials, work, equipment, transport, subcontract, other
    title: Mapped[str] = mapped_column(String(300))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=1)
    unit: Mapped[str] = mapped_column(String(30), default="", server_default="")
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    material_id: Mapped[int | None] = mapped_column(ForeignKey("materials.id"), nullable=True)
