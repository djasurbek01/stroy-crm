from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Payment(Base):
    """Платёж из банковской выписки. direction: out (расход) или in (приход)."""

    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("organization_id", "dedup_key", name="uq_payment_dedup"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    counterparty_id: Mapped[int | None] = mapped_column(ForeignKey("counterparties.id"), nullable=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True, index=True)
    match: Mapped[str] = mapped_column(String(10), default="")
    pay_date: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    direction: Mapped[str] = mapped_column(String(10), default="out")
    purpose: Mapped[str] = mapped_column(Text, default="")
    party_name: Mapped[str] = mapped_column(String(300), default="")
    party_inn: Mapped[str] = mapped_column(String(20), default="")
    doc_number: Mapped[str] = mapped_column(String(50), default="")
    dedup_key: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
