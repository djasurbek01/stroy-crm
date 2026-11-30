"""Ограничение частоты через базу: работает при нескольких процессах и переживает перезапуск."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import config
from .sec_models import RateEvent


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def client_ip(request: Request) -> str:
    """За прокси адрес берём из X-Forwarded-For, но только если прокси доверенный."""
    if config.TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:100]
    return (request.client.host if request.client else "unknown")[:100]


def count(db: Session, bucket: str, key: str, window: timedelta) -> int:
    since = _now() - window
    return db.scalar(
        select(func.count()).select_from(RateEvent).where(
            RateEvent.bucket == bucket, RateEvent.key == key, RateEvent.created_at >= since
        )
    )


def hit(db: Session, bucket: str, key: str) -> None:
    db.add(RateEvent(bucket=bucket, key=key[:200]))


def clear(db: Session, bucket: str, key: str) -> None:
    db.execute(delete(RateEvent).where(RateEvent.bucket == bucket, RateEvent.key == key))


def check(db: Session, bucket: str, key: str, limit: int, window: timedelta) -> None:
    """Бросает 429, если за окно уже было limit и больше событий."""
    if count(db, bucket, key, window) >= limit:
        raise HTTPException(
            status_code=429,
            detail="too_many_attempts",
            headers={"Retry-After": str(int(window.total_seconds()))},
        )


def prune(db: Session, older_than: timedelta = timedelta(days=2)) -> None:
    db.execute(delete(RateEvent).where(RateEvent.created_at < _now() - older_than))
