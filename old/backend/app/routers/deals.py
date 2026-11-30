from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..access import check_counterparty, check_user
from ..crm_engine import ensure_default, event, run_automations
from ..crm_models import Deal, DealEvent, DealItem, Pipeline, Stage, Todo
from ..crm_schemas import DealDetail, DealIn, DealOut, DealPatch, EventOut, ItemOut, MoveIn, NoteIn, TodoIn, TodoOut, TodoPatch
from ..permissions import require
from ..deps import current_user, get_db
from ..sqlutil import Paging, contains_any
from ..models import Counterparty, User

router = APIRouter(tags=["deals"])


def _own_deal(db: Session, user: User, deal_id: int) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None or deal.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="deal_not_found")
    return deal


def _stage_kinds(db: Session, org: int) -> dict[int, Stage]:
    return {s.id: s for s in db.scalars(select(Stage).where(Stage.organization_id == org))}


def _deal_out(deal: Deal, stages: dict[int, Stage]) -> DealOut:
    out = DealOut.model_validate(deal)
    stage = stages.get(deal.stage_id)
    out.state = stage.kind if stage else "open"
    return out


def _detail(db: Session, deal: Deal) -> DealDetail:
    stages = _stage_kinds(db, deal.organization_id)
    events = db.scalars(select(DealEvent).where(DealEvent.deal_id == deal.id).order_by(DealEvent.id.desc())).all()
    todos = db.scalars(select(Todo).where(Todo.deal_id == deal.id).order_by(Todo.done, Todo.id)).all()
    items = db.scalars(select(DealItem).where(DealItem.deal_id == deal.id).order_by(DealItem.position, DealItem.id)).all()
    base = _deal_out(deal, stages).model_dump()
    return DealDetail(
        **base,
        events=list(events),
        todos=list(todos),
        items=[ItemOut(title=i.title, quantity=float(i.quantity), unit=i.unit, price=float(i.price), total=float(i.quantity * i.price)) for i in items],
        offer_note=deal.offer_note or "",
        offer_valid_until=deal.offer_valid_until,
        offer_shared=bool(deal.offer_token),
        offer_accepted_at=deal.offer_accepted_at,
    )


def _customer(db: Session, user: User, payload: DealIn) -> int | None:
    if payload.counterparty_id is not None:
        check_counterparty(db, user, payload.counterparty_id)
        return payload.counterparty_id
    name = (payload.customer_name or "").strip()
    if not name:
        return None
    found = db.scalar(
        select(Counterparty).where(Counterparty.organization_id == user.organization_id, Counterparty.name == name)
    )
    if found:
        return found.id
    party = Counterparty(
        organization_id=user.organization_id, name=name, kind="customer", phone=(payload.customer_phone or "").strip()
    )
    db.add(party)
    db.flush()
    return party.id


@router.get("/deals", response_model=list[DealOut])
def list_deals(
    pipeline_id: int | None = None,
    responsible_id: int | None = None,
    q: str | None = None,
    unsorted: bool = False,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Deal).where(Deal.organization_id == user.organization_id, Deal.unsorted.is_(unsorted))
    if pipeline_id is not None:
        query = query.where(Deal.pipeline_id == pipeline_id)
    if responsible_id is not None:
        query = query.where(Deal.responsible_id == responsible_id)
    if q and q.strip():
        query = query.where(contains_any(db, [Deal.title, Deal.address], q))
    deals = db.scalars(paging.apply(db, query.order_by(Deal.id))).all()
    stages = _stage_kinds(db, user.organization_id)
    return [_deal_out(d, stages) for d in deals]


@router.post("/deals", response_model=DealDetail, status_code=201)
def create_deal(payload: DealIn, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    ensure_default(db, user.organization_id)
    pipeline = db.get(Pipeline, payload.pipeline_id)
    if pipeline is None or pipeline.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="pipeline_not_found")
    if payload.stage_id is not None:
        stage = db.get(Stage, payload.stage_id)
        if stage is None or stage.pipeline_id != pipeline.id:
            raise HTTPException(status_code=404, detail="stage_not_found")
    else:
        stage = db.scalar(select(Stage).where(Stage.pipeline_id == pipeline.id).order_by(Stage.position, Stage.id))
        if stage is None:
            raise HTTPException(status_code=409, detail="pipeline_has_no_stages")
    check_user(db, user, payload.responsible_id)
    deal = Deal(
        organization_id=user.organization_id,
        pipeline_id=pipeline.id,
        stage_id=stage.id,
        title=payload.title.strip(),
        counterparty_id=_customer(db, user, payload),
        amount=Decimal(str(payload.amount)),
        responsible_id=payload.responsible_id or user.id,
        due_date=payload.due_date,
        address=payload.address.strip(),
        closed_at=datetime.now(timezone.utc).replace(tzinfo=None) if stage.kind != "open" else None,
    )
    db.add(deal)
    db.flush()
    event(db, deal, "created", f"Сделка создана на этапе «{stage.name}»", user.id, to_stage_id=stage.id)
    run_automations(db, deal, stage, user)
    db.commit()
    return _detail(db, deal)


@router.get("/deals/{deal_id}", response_model=DealDetail)
def get_deal(deal_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _detail(db, _own_deal(db, user, deal_id))


@router.patch("/deals/{deal_id}", response_model=DealDetail)
def patch_deal(deal_id: int, payload: DealPatch, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    deal = _own_deal(db, user, deal_id)
    changes = payload.model_dump(exclude_unset=True)
    if "counterparty_id" in changes:
        check_counterparty(db, user, changes["counterparty_id"])
    if "responsible_id" in changes:
        check_user(db, user, changes["responsible_id"])
    if "amount" in changes and changes["amount"] is not None:
        changes["amount"] = Decimal(str(changes["amount"]))
    for field, value in changes.items():
        if field in ("title", "address") and value is None:
            continue
        setattr(deal, field, value)
    db.commit()
    return _detail(db, deal)


@router.post("/deals/{deal_id}/move", response_model=DealDetail)
def move_deal(deal_id: int, payload: MoveIn, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    deal = _own_deal(db, user, deal_id)
    target = db.get(Stage, payload.stage_id)
    if target is None or target.organization_id != user.organization_id or target.pipeline_id != deal.pipeline_id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    if target.id != deal.stage_id:
        old = db.get(Stage, deal.stage_id)
        deal.stage_id = target.id
        deal.closed_at = datetime.now(timezone.utc).replace(tzinfo=None) if target.kind != "open" else None
        event(
            db, deal, "moved", f"Этап: «{old.name if old else '—'}» → «{target.name}»", user.id,
            from_stage_id=old.id if old else None, to_stage_id=target.id,
        )
        run_automations(db, deal, target, user)
        db.commit()
    return _detail(db, deal)


@router.post("/deals/{deal_id}/notes", response_model=DealDetail, status_code=201)
def add_note(deal_id: int, payload: NoteIn, user: User = Depends(require("deals.write")), db: Session = Depends(get_db)):
    deal = _own_deal(db, user, deal_id)
    event(db, deal, "note", payload.text.strip(), user.id)
    db.commit()
    return _detail(db, deal)


# --- личные задачи ---

def _own_todo(db: Session, user: User, todo_id: int) -> Todo:
    todo = db.get(Todo, todo_id)
    if todo is None or todo.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="todo_not_found")
    return todo


@router.get("/todos", response_model=list[TodoOut])
def list_todos(
    mine: bool = False,
    done: bool | None = None,
    deal_id: int | None = None,
    paging: Paging = Depends(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    query = select(Todo).where(Todo.organization_id == user.organization_id)
    if mine:
        query = query.where(Todo.assignee_id == user.id)
    if done is not None:
        query = query.where(Todo.done.is_(done))
    if deal_id is not None:
        query = query.where(Todo.deal_id == deal_id)
    return db.scalars(paging.apply(db, query.order_by(Todo.done, Todo.due_date.is_(None), Todo.due_date, Todo.id))).all()


@router.post("/todos", response_model=TodoOut, status_code=201)
def create_todo(payload: TodoIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    check_user(db, user, payload.assignee_id)
    if payload.deal_id is not None:
        _own_deal(db, user, payload.deal_id)
    todo = Todo(
        organization_id=user.organization_id,
        title=payload.title.strip(),
        assignee_id=payload.assignee_id or user.id,
        due_date=payload.due_date,
        deal_id=payload.deal_id,
        project_id=payload.project_id,
        created_by=user.id,
    )
    db.add(todo)
    db.commit()
    return todo


@router.patch("/todos/{todo_id}", response_model=TodoOut)
def patch_todo(todo_id: int, payload: TodoPatch, user: User = Depends(current_user), db: Session = Depends(get_db)):
    todo = _own_todo(db, user, todo_id)
    changes = payload.model_dump(exclude_unset=True)
    if "assignee_id" in changes:
        check_user(db, user, changes["assignee_id"])
    for field, value in changes.items():
        if field in ("title", "done") and value is None:
            continue
        setattr(todo, field, value)
    db.commit()
    return todo
