from datetime import datetime

from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker, with_loader_criteria

from . import config


class Base(DeclarativeBase):
    pass


class SoftDeleteMixin:
    """Запись не удаляется физически: ставится deleted_at, а обычные запросы её не видят.

    Видимость возвращает execution_options(include_deleted=True): так работает «Корзина».
    """

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


@event.listens_for(Session, "do_orm_execute")
def _hide_deleted(state):
    if state.is_select and not state.execution_options.get("include_deleted", False):
        state.statement = state.statement.options(
            with_loader_criteria(SoftDeleteMixin, lambda cls: cls.deleted_at.is_(None), include_aliases=True)
        )


def py_lower(value):
    """SQLite умеет lower() только для латиницы, поэтому регистр кириллицы приводим сами."""
    return value.lower() if isinstance(value, str) else value


def configure_engine(engine, foreign_keys: bool = False) -> None:
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):
        dbapi_connection.create_function("py_lower", 1, py_lower, deterministic=True)
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")  # читатели не мешают писателю
        cursor.execute("PRAGMA busy_timeout=5000")  # ждать до 5 секунд вместо ошибки «database is locked»
        cursor.execute("PRAGMA synchronous=NORMAL")
        if foreign_keys:
            cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


_connect_args = {"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(config.DATABASE_URL, connect_args=_connect_args)
configure_engine(engine)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
