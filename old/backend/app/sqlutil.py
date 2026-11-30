"""Поиск без учёта регистра и постраничность на стороне базы, а не в памяти."""
from fastapi import Query, Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

MAX_LIMIT = 1000
DEFAULT_LIMIT = 500


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def contains_any(db: Session, columns, needle: str):
    """Условие «любая из колонок содержит needle», регистр не важен, в том числе для кириллицы."""
    pattern = f"%{_escape(needle.strip().lower())}%"
    lowered = func.py_lower if db.get_bind().dialect.name == "sqlite" else func.lower
    return or_(*[lowered(func.coalesce(column, "")).like(pattern, escape="\\") for column in columns])


class Paging:
    """Параметры limit и offset. Общее число отдаётся в заголовке X-Total-Count."""

    def __init__(
        self,
        response: Response,
        limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
        offset: int = Query(0, ge=0),
    ):
        self.response = response
        self.limit = limit
        self.offset = offset

    def apply(self, db: Session, query):
        from sqlalchemy import select

        total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
        self.response.headers["X-Total-Count"] = str(total)
        return query.limit(self.limit).offset(self.offset)
