"""Аналитика воронки: сделки по этапам, конверсия, длительность этапов, цели и план."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..crm_engine import ensure_default
from ..crm_models import Deal, DealEvent, Goal, Pipeline, Stage
from ..permissions import require
from .. import audit
from ..deps import current_user, get_db
from ..models import User

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def month_bounds(month: str) -> tuple[datetime, datetime]:
    try:
        start = datetime.strptime(month, "%Y-%m")
    except ValueError:
        raise HTTPException(status_code=422, detail="bad_month")
    end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


def won_in_month(db: Session, org: int, month: str) -> tuple[Decimal, int]:
    start, end = month_bounds(month)
    won_stage_ids = [s.id for s in db.scalars(select(Stage).where(Stage.organization_id == org, Stage.kind == "won"))]
    if not won_stage_ids:
        return Decimal(0), 0
    deals = db.scalars(
        select(Deal).where(
            Deal.organization_id == org,
            Deal.stage_id.in_(won_stage_ids),
            Deal.closed_at.is_not(None),
            Deal.closed_at >= start,
            Deal.closed_at < end,
        )
    ).all()
    return sum((d.amount for d in deals), Decimal(0)), len(deals)


@router.get("/funnel")
def funnel(
    pipeline_id: int | None = None,
    days: int | None = None,
    user: User = Depends(require("analytics.read")),
    db: Session = Depends(get_db),
):
    org = user.organization_id
    ensure_default(db, org)
    pipelines = db.scalars(select(Pipeline).where(Pipeline.organization_id == org).order_by(Pipeline.position, Pipeline.id)).all()
    pipeline = next((p for p in pipelines if p.id == pipeline_id), None) if pipeline_id else pipelines[0]
    if pipeline is None:
        raise HTTPException(status_code=404, detail="pipeline_not_found")

    stages = db.scalars(select(Stage).where(Stage.pipeline_id == pipeline.id).order_by(Stage.position, Stage.id)).all()
    flow = [s for s in stages if s.kind != "lost"]  # путь сделки к успеху
    rank = {s.id: i for i, s in enumerate(flow)}
    by_id = {s.id: s for s in stages}

    query = select(Deal).where(Deal.organization_id == org, Deal.pipeline_id == pipeline.id, Deal.unsorted.is_(False))
    if days:
        query = query.where(Deal.created_at >= _now() - timedelta(days=days))
    deals = db.scalars(query).all()
    events: dict[int, list[DealEvent]] = defaultdict(list)
    if deals:
        for e in db.scalars(
            select(DealEvent)
            .where(DealEvent.deal_id.in_([d.id for d in deals]), DealEvent.to_stage_id.is_not(None))
            .order_by(DealEvent.id)
        ):
            events[e.deal_id].append(e)

    now = _now()
    count_now: dict[int, int] = defaultdict(int)
    sum_now: dict[int, Decimal] = defaultdict(Decimal)
    max_rank: dict[int, int] = {}
    durations: dict[int, list[float]] = defaultdict(list)
    cycle_days: list[float] = []

    for deal in deals:
        count_now[deal.stage_id] += 1
        sum_now[deal.stage_id] += deal.amount
        visits = [(e.created_at, e.to_stage_id) for e in events[deal.id]]
        if not visits or visits[-1][1] != deal.stage_id:
            visits.append((deal.created_at if not visits else visits[-1][0], deal.stage_id))
        max_rank[deal.id] = max((rank[s] for _, s in visits if s in rank), default=-1)
        for i, (when, stage_id) in enumerate(visits):
            stage = by_id.get(stage_id)
            if stage is None or stage.kind != "open":
                continue
            leave = visits[i + 1][0] if i + 1 < len(visits) else now
            durations[stage_id].append(max((leave - when).total_seconds(), 0) / 86400)
        current = by_id.get(deal.stage_id)
        if current is not None and current.kind == "won" and deal.closed_at:
            cycle_days.append(max((deal.closed_at - deal.created_at).total_seconds(), 0) / 86400)

    rows = []
    previous_reached = None
    first_reached = None
    for i, stage in enumerate(flow):
        reached = sum(1 for r in max_rank.values() if r >= i)
        if first_reached is None:
            first_reached = reached
        rows.append(
            {
                "id": stage.id,
                "name": stage.name,
                "kind": stage.kind,
                "count": count_now[stage.id],
                "sum": float(sum_now[stage.id]),
                "reached": reached,
                "conversion_prev": None if previous_reached in (None, 0) else round(reached / previous_reached * 100),
                "avg_days": round(sum(durations[stage.id]) / len(durations[stage.id]), 1) if durations[stage.id] else None,
            }
        )
        previous_reached = reached

    lost_ids = {s.id for s in stages if s.kind == "lost"}
    won_ids = {s.id for s in stages if s.kind == "won"}
    won = [d for d in deals if d.stage_id in won_ids]
    lost = [d for d in deals if d.stage_id in lost_ids]
    open_deals = [d for d in deals if d.stage_id not in won_ids | lost_ids]
    closed = len(won) + len(lost)
    return {
        "pipeline_id": pipeline.id,
        "stages": rows,
        "lost": {"count": len(lost), "sum": float(sum((d.amount for d in lost), Decimal(0)))},
        "totals": {
            "deals": len(deals),
            "open": len(open_deals),
            "open_sum": float(sum((d.amount for d in open_deals), Decimal(0))),
            "won": len(won),
            "won_sum": float(sum((d.amount for d in won), Decimal(0))),
            "lost": len(lost),
            "win_rate": round(len(won) / closed * 100) if closed else None,
            "avg_cycle_days": round(sum(cycle_days) / len(cycle_days), 1) if cycle_days else None,
            "overall_conversion": round(rows[-1]["reached"] / first_reached * 100) if rows and first_reached else None,
        },
    }


class GoalIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: float = Field(ge=0)


def _goal_out(db: Session, org: int, month: str) -> dict:
    goal = db.scalar(select(Goal).where(Goal.organization_id == org, Goal.month == month))
    amount = goal.amount if goal else Decimal(0)
    sum_won, count_won = won_in_month(db, org, month)
    return {
        "month": month,
        "amount": float(amount),
        "won_sum": float(sum_won),
        "won_count": count_won,
        "progress": round(float(sum_won) / float(amount) * 100) if amount else None,
    }


@router.get("/goal")
def get_goal(month: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _goal_out(db, user.organization_id, month or _now().strftime("%Y-%m"))


@router.put("/goal")
def set_goal(payload: GoalIn, user: User = Depends(require("goal.write")), db: Session = Depends(get_db)):
    goal = db.scalar(select(Goal).where(Goal.organization_id == user.organization_id, Goal.month == payload.month))
    if goal is None:
        goal = Goal(organization_id=user.organization_id, month=payload.month)
        db.add(goal)
    old = float(goal.amount) if goal.amount is not None else 0
    goal.amount = Decimal(str(payload.amount))
    audit.log(db, user, "update", "goal", None, f"План продаж на {payload.month}: {old:,.0f} → {payload.amount:,.0f} ₽".replace(",", " "), month=payload.month)
    db.commit()
    return _goal_out(db, user.organization_id, payload.month)
