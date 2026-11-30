"""Окончательное удаление того, что лежит в корзине дольше срока (по умолчанию 30 дней).

Запуск раз в сутки из cron: python -m app.purge
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import config, ratelimit
from .biz_models import Contract, Purchase
from .crm_models import Deal, DealEvent, Todo
from .db import SessionLocal
from .doc_models import Document, DocumentApproval, DocumentVersion
from .fin_models import Payment
from .models import Counterparty
from .sec_models import PasswordReset, RateEvent, TelegramOutbox

KEEP_DAYS = 30
ALL = {"include_deleted": True}


def _expired(db: Session, model, cutoff):
    return [
        row.id
        for row in db.scalars(select(model).where(model.deleted_at.is_not(None), model.deleted_at < cutoff).execution_options(**ALL))
    ]


def purge(db: Session, days: int = KEEP_DAYS, now: datetime | None = None) -> dict[str, int]:
    cutoff = (now or datetime.now(timezone.utc).replace(tzinfo=None)) - timedelta(days=days)
    counts = {}

    deals = _expired(db, Deal, cutoff)
    if deals:
        db.execute(delete(DealEvent).where(DealEvent.deal_id.in_(deals)))
        db.execute(delete(Todo).where(Todo.deal_id.in_(deals)))
        db.execute(delete(Deal).where(Deal.id.in_(deals)).execution_options(**ALL))
    counts["deals"] = len(deals)

    docs = _expired(db, Document, cutoff)
    files = []
    if docs:
        files = [v.stored_path for v in db.scalars(select(DocumentVersion).where(DocumentVersion.document_id.in_(docs)))]
        db.execute(update(Payment).where(Payment.document_id.in_(docs)).values(document_id=None, match=""))
        db.execute(delete(DocumentApproval).where(DocumentApproval.document_id.in_(docs)))
        db.execute(delete(DocumentVersion).where(DocumentVersion.document_id.in_(docs)))
        db.execute(delete(Document).where(Document.id.in_(docs)).execution_options(**ALL))
    counts["documents"] = len(docs)

    contracts = _expired(db, Contract, cutoff)
    if contracts:
        db.execute(update(Document).where(Document.contract_id.in_(contracts)).values(contract_id=None).execution_options(**ALL))
        db.execute(update(Purchase).where(Purchase.contract_id.in_(contracts)).values(contract_id=None).execution_options(**ALL))
        db.execute(delete(Contract).where(Contract.id.in_(contracts)).execution_options(**ALL))
    counts["contracts"] = len(contracts)

    purchases = _expired(db, Purchase, cutoff)
    if purchases:
        db.execute(delete(Purchase).where(Purchase.id.in_(purchases)).execution_options(**ALL))
    counts["purchases"] = len(purchases)

    parties = _expired(db, Counterparty, cutoff)
    if parties:
        for model in (Deal, Document, Contract, Purchase, Payment):
            stmt = update(model).where(model.counterparty_id.in_(parties)).values(counterparty_id=None)
            db.execute(stmt.execution_options(**ALL) if hasattr(model, "deleted_at") else stmt)
        db.execute(delete(Counterparty).where(Counterparty.id.in_(parties)).execution_options(**ALL))
    counts["contacts"] = len(parties)

    db.commit()
    # файлы удаляем после успешной фиксации базы, чтобы не потерять их при откате
    for relative in files:
        try:
            (Path(config.STORAGE_DIR) / relative).unlink(missing_ok=True)
        except OSError:
            pass
    return counts


def housekeeping(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Чистит служебные таблицы, которые иначе росли бы без конца. Журнал действий не трогает никогда."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    old = now - timedelta(days=2)
    rate = db.execute(delete(RateEvent).where(RateEvent.created_at < old)).rowcount
    resets = db.execute(
        delete(PasswordReset).where((PasswordReset.expires_at < now - timedelta(days=1)) | (PasswordReset.used_at.is_not(None)))
    ).rowcount
    month = now - timedelta(days=30)
    outbox = db.execute(
        delete(TelegramOutbox).where(
            ((TelegramOutbox.sent_at.is_not(None)) & (TelegramOutbox.sent_at < month))
            | ((TelegramOutbox.failed.is_(True)) & (TelegramOutbox.created_at < month))
        )
    ).rowcount
    db.commit()
    return {"rate_events": rate, "password_resets": resets, "outbox": outbox}


def main() -> int:
    with SessionLocal() as db:
        counts = purge(db)
        service = housekeeping(db)
    print("Удалено навсегда:", ", ".join(f"{k}={v}" for k, v in counts.items()))
    print("Служебные таблицы очищены:", ", ".join(f"{k}={v}" for k, v in service.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
