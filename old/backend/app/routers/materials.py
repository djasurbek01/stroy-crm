"""Материалы и склад: справочник, остатки, приход, выдача на объекты, списание, заявки с объектов и закупка недостающего.
Остаток считается по движениям, а не хранится числом: любое число можно объяснить документами и операциями."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import notify
from ..access import check_counterparty, own_project
from ..biz_models import Purchase
from ..deps import get_db
from ..mgmt_models import Estimate, EstimateItem, Material, MaterialRequest, StockMovement
from ..models import Project, User
from ..permissions import can, require

router = APIRouter(tags=["materials"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Qty = Annotated[Decimal, Field(gt=0, le=1_000_000_000, max_digits=17, decimal_places=3)]
Price = Annotated[Decimal, Field(ge=0, le=100_000_000, max_digits=14, decimal_places=2)]
OPEN_REQUEST = ("new", "partial", "purchase")


class MaterialIn(BaseModel):
    name: Name
    unit: str = Field(default="шт", min_length=1, max_length=30)
    min_stock: Annotated[Decimal, Field(ge=0, le=1_000_000_000, max_digits=17, decimal_places=3)] = Decimal(0)


class MaterialPatch(BaseModel):
    name: Name | None = None
    unit: str | None = Field(default=None, min_length=1, max_length=30)
    min_stock: Annotated[Decimal, Field(ge=0, le=1_000_000_000, max_digits=17, decimal_places=3)] | None = None
    active: bool | None = None


class MovementIn(BaseModel):
    kind: Literal["in", "out", "writeoff"]
    quantity: Qty
    price: Price | None = None
    project_id: int | None = None
    counterparty_id: int | None = None
    doc_number: str = Field(default="", max_length=50)
    moved_on: date | None = None
    note: str = Field(default="", max_length=300)


class RequestIn(BaseModel):
    material_id: int | None = None
    item: str = Field(default="", max_length=200)
    quantity: Qty
    unit: str = Field(default="", max_length=30)
    needed_by: date | None = None
    reason: str = Field(default="", max_length=300)


class IssueIn(BaseModel):
    quantity: Qty | None = None  # сколько выдать сейчас; по умолчанию всё, что осталось по заявке и есть на складе
    material_id: int | None = None  # привязать заявку к материалу справочника, если он не был указан


class ReceiveIn(BaseModel):
    price: Price | None = None
    doc_number: str = Field(default="", max_length=50)
    moved_on: date | None = None


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _f(value) -> float:
    return float(value or 0)


# ---------- остатки ----------

def stock_levels(db: Session, organization_id: int) -> dict[int, dict]:
    """Остаток, резерв и средняя цена прихода по каждому материалу организации."""
    levels: dict[int, dict] = {}
    for m in db.scalars(select(Material).where(Material.organization_id == organization_id)):
        levels[m.id] = {"in": Decimal(0), "out": Decimal(0), "in_cost": Decimal(0), "reserved": Decimal(0)}
    for mv in db.scalars(select(StockMovement).where(StockMovement.organization_id == organization_id)):
        lv = levels.get(mv.material_id)
        if lv is None:
            continue
        if mv.kind == "in":
            lv["in"] += mv.quantity
            lv["in_cost"] += mv.quantity * mv.price
        else:
            lv["out"] += mv.quantity
    for req in db.scalars(select(MaterialRequest).where(MaterialRequest.organization_id == organization_id, MaterialRequest.material_id.is_not(None), MaterialRequest.status.in_(OPEN_REQUEST))):
        lv = levels.get(req.material_id)
        if lv is not None:
            lv["reserved"] += max(req.quantity - req.issued, Decimal(0))
    for lv in levels.values():
        lv["stock"] = lv["in"] - lv["out"]
        lv["avg_price"] = (lv["in_cost"] / lv["in"]) if lv["in"] > 0 else Decimal(0)
    return levels


def _material_out(m: Material, lv: dict) -> dict:
    stock = lv["stock"]
    return {
        "id": m.id, "name": m.name, "unit": m.unit, "min_stock": _f(m.min_stock), "active": m.active,
        "stock": _f(stock), "reserved": _f(lv["reserved"]), "available": _f(stock - lv["reserved"]),
        "avg_price": _f(lv["avg_price"]), "value": _f(stock * lv["avg_price"]),
        "low": bool(m.min_stock > 0 and stock < m.min_stock),
    }


def _own_material(db: Session, user: User, material_id: int) -> Material:
    m = db.get(Material, material_id)
    if m is None or m.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="material_not_found")
    return m


def _alert_low(db: Session, m: Material, stock: Decimal) -> None:
    if m.min_stock > 0 and stock < m.min_stock:
        notify.push(db, m.organization_id, notify.people(db, m.organization_id, ("owner", "storekeeper", "buyer")),
                    f"Низкий остаток: {m.name}, осталось {float(stock):g} {m.unit} (минимум {float(m.min_stock):g})",
                    link="#/warehouse", dedupe=f"low:{m.id}:{_today()}")


@router.get("/materials")
def list_materials(low: bool = False, q: str = "", user: User = Depends(require("materials.read")), db: Session = Depends(get_db)):
    levels = stock_levels(db, user.organization_id)
    needle = q.strip().casefold()
    rows = []
    for m in db.scalars(select(Material).where(Material.organization_id == user.organization_id).order_by(Material.name)):
        if needle and needle not in m.name.casefold():
            continue
        out = _material_out(m, levels[m.id])
        if low and not out["low"]:
            continue
        rows.append(out)
    return rows


@router.post("/materials", status_code=201)
def create_material(payload: MaterialIn, user: User = Depends(require("materials.write")), db: Session = Depends(get_db)):
    name = payload.name.strip()
    if any(m.name.casefold() == name.casefold() for m in db.scalars(select(Material).where(Material.organization_id == user.organization_id))):
        raise HTTPException(status_code=409, detail="material_exists")
    m = Material(organization_id=user.organization_id, name=name, unit=payload.unit.strip(), min_stock=payload.min_stock)
    db.add(m)
    db.commit()
    return _material_out(m, stock_levels(db, user.organization_id)[m.id])


@router.patch("/materials/{material_id}")
def update_material(material_id: int, payload: MaterialPatch, user: User = Depends(require("materials.write")), db: Session = Depends(get_db)):
    m = _own_material(db, user, material_id)
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        new = changes["name"].strip()
        if any(o.id != m.id and o.name.casefold() == new.casefold() for o in db.scalars(select(Material).where(Material.organization_id == m.organization_id))):
            raise HTTPException(status_code=409, detail="material_exists")
    for key, value in changes.items():
        if value is not None:
            setattr(m, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    return _material_out(m, stock_levels(db, user.organization_id)[m.id])


def _movement_out(mv: StockMovement, projects: dict[int, str]) -> dict:
    return {
        "id": mv.id, "kind": mv.kind, "quantity": _f(mv.quantity), "price": _f(mv.price), "amount": _f(mv.quantity * mv.price),
        "project_id": mv.project_id, "project_name": projects.get(mv.project_id, "") if mv.project_id else "", "counterparty_id": mv.counterparty_id,
        "doc_number": mv.doc_number, "note": mv.note, "moved_on": mv.moved_on.isoformat(), "created_by": mv.created_by,
        "request_id": mv.request_id, "purchase_id": mv.purchase_id,
    }


def _project_names(db: Session, organization_id: int) -> dict[int, str]:
    return {p.id: p.name for p in db.scalars(select(Project).where(Project.organization_id == organization_id))}


@router.get("/materials/{material_id}/movements")
def material_movements(material_id: int, user: User = Depends(require("materials.read")), db: Session = Depends(get_db)):
    m = _own_material(db, user, material_id)
    names = _project_names(db, user.organization_id)
    rows = db.scalars(select(StockMovement).where(StockMovement.material_id == m.id).order_by(StockMovement.moved_on.desc(), StockMovement.id.desc()).limit(300))
    return [_movement_out(mv, names) for mv in rows]


def _add_movement(db: Session, user: User, m: Material, payload: MovementIn, *, request_id: int | None = None, purchase_id: int | None = None) -> StockMovement:
    levels = stock_levels(db, m.organization_id)[m.id]
    price = payload.price
    if payload.kind == "in":
        if price is None:
            price = Decimal(0)
        check_counterparty(db, user, payload.counterparty_id)
    else:
        if payload.kind == "out" and payload.project_id is None:
            raise HTTPException(status_code=422, detail="project_required")
        if payload.kind == "writeoff" and not payload.note.strip():
            raise HTTPException(status_code=422, detail="note_required")
        if payload.project_id is not None:
            own_project(db, user, payload.project_id)
        if payload.quantity > levels["stock"]:
            raise HTTPException(status_code=409, detail="not_enough_stock")
        price = levels["avg_price"].quantize(Decimal("0.01"))  # выдача и списание по средней цене прихода
    mv = StockMovement(
        organization_id=m.organization_id, material_id=m.id, kind=payload.kind, quantity=payload.quantity, price=price,
        project_id=payload.project_id, counterparty_id=payload.counterparty_id if payload.kind == "in" else None, request_id=request_id, purchase_id=purchase_id,
        doc_number=payload.doc_number.strip(), note=payload.note.strip(), moved_on=payload.moved_on or _today(), created_by=user.name,
    )
    db.add(mv)
    db.flush()
    if payload.kind != "in":
        _alert_low(db, m, levels["stock"] - payload.quantity)
    return mv


@router.post("/materials/{material_id}/movements", status_code=201)
def add_movement(material_id: int, payload: MovementIn, user: User = Depends(require("materials.write")), db: Session = Depends(get_db)):
    """Приход (от поставщика), выдача на объект или списание. Выдавать и списывать может кладовщик и владелец."""
    m = _own_material(db, user, material_id)
    if payload.kind in ("out", "writeoff") and not can(user.role, "materials.issue"):
        raise HTTPException(status_code=403, detail="forbidden")
    mv = _add_movement(db, user, m, payload)
    db.commit()
    return _movement_out(mv, _project_names(db, user.organization_id))


# ---------- заявки с объектов ----------

def _request_out(r: MaterialRequest, projects: dict[int, str], levels: dict[int, dict]) -> dict:
    lv = levels.get(r.material_id) if r.material_id else None
    remaining = max(r.quantity - r.issued, Decimal(0))
    return {
        "id": r.id, "project_id": r.project_id, "project_name": projects.get(r.project_id, ""), "material_id": r.material_id, "item": r.item,
        "quantity": _f(r.quantity), "unit": r.unit, "issued": _f(r.issued), "remaining": _f(remaining), "needed_by": r.needed_by.isoformat() if r.needed_by else None,
        "reason": r.reason, "status": r.status, "purchase_id": r.purchase_id, "created_by": r.created_by,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "in_stock": _f(lv["stock"]) if lv else None, "shortage": _f(max(remaining - lv["stock"], Decimal(0))) if lv and r.status in OPEN_REQUEST else None,
        "overdue": bool(r.needed_by and r.needed_by < _today() and r.status in OPEN_REQUEST),
    }


def _own_request(db: Session, user: User, request_id: int) -> MaterialRequest:
    r = db.get(MaterialRequest, request_id)
    if r is None or r.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="request_not_found")
    return r


@router.get("/material-requests")
def all_requests(status: str = "", user: User = Depends(require("materials.read")), db: Session = Depends(get_db)):
    """Все заявки организации: склад видит здесь, что нужно выдать."""
    query = select(MaterialRequest).where(MaterialRequest.organization_id == user.organization_id)
    if status:
        query = query.where(MaterialRequest.status == status)
    names, levels = _project_names(db, user.organization_id), stock_levels(db, user.organization_id)
    return [_request_out(r, names, levels) for r in db.scalars(query.order_by(MaterialRequest.id.desc()).limit(500))]


@router.get("/projects/{project_id}/material-requests")
def project_requests(project_id: int, user: User = Depends(require("materials.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    names, levels = _project_names(db, user.organization_id), stock_levels(db, user.organization_id)
    rows = db.scalars(select(MaterialRequest).where(MaterialRequest.project_id == project_id).order_by(MaterialRequest.id.desc()))
    return [_request_out(r, names, levels) for r in rows]


@router.post("/projects/{project_id}/material-requests", status_code=201)
def create_request(project_id: int, payload: RequestIn, user: User = Depends(require("materials.request")), db: Session = Depends(get_db)):
    """Заявка прораба на материалы для объекта."""
    project = own_project(db, user, project_id)
    material = _own_material(db, user, payload.material_id) if payload.material_id is not None else None
    item = material.name if material else payload.item.strip()
    if not item:
        raise HTTPException(status_code=422, detail="item_required")
    req = MaterialRequest(
        organization_id=project.organization_id, project_id=project.id, material_id=material.id if material else None, item=item, quantity=payload.quantity,
        unit=(material.unit if material else payload.unit.strip()), needed_by=payload.needed_by, reason=payload.reason.strip(), created_by=user.name,
    )
    db.add(req)
    db.flush()
    notify.push(db, project.organization_id, notify.people(db, project.organization_id, ("owner", "storekeeper")),
                f"Заявка на материалы («{project.name}»): {item}, {float(req.quantity):g} {req.unit}", project_id=project.id, link="#/warehouse", except_user=user.id)
    db.commit()
    return _request_out(req, {project.id: project.name}, stock_levels(db, project.organization_id))


@router.post("/material-requests/{request_id}/issue")
def issue_request(request_id: int, payload: IssueIn, user: User = Depends(require("materials.issue")), db: Session = Depends(get_db)):
    """Выдать материал по заявке. Если на складе меньше, выдаётся сколько есть, остаток заявки можно отправить в закупку."""
    req = _own_request(db, user, request_id)
    if req.status not in OPEN_REQUEST:
        raise HTTPException(status_code=409, detail="request_closed")
    if req.material_id is None:
        if payload.material_id is None:
            raise HTTPException(status_code=422, detail="material_not_linked")
        req.material_id = _own_material(db, user, payload.material_id).id
    m = db.get(Material, req.material_id)
    stock = stock_levels(db, req.organization_id)[m.id]["stock"]
    remaining = req.quantity - req.issued
    now = min(payload.quantity or remaining, remaining, stock)
    if now <= 0:
        raise HTTPException(status_code=409, detail="not_enough_stock")
    _add_movement(db, user, m, MovementIn(kind="out", quantity=now, project_id=req.project_id, note=f"Заявка №{req.id}"), request_id=req.id)
    req.issued += now
    req.status = "issued" if req.issued >= req.quantity else "partial"
    project = db.get(Project, req.project_id)
    notify.push(db, req.organization_id, notify.people(db, req.organization_id, ("owner", "pm", "foreman")),
                f"Материал выдан на «{project.name}»: {m.name}, {float(now):g} {m.unit}" + (" (не всё)" if req.status == "partial" else ""),
                project_id=req.project_id, link="#/warehouse", except_user=user.id)
    db.commit()
    return _request_out(req, _project_names(db, req.organization_id), stock_levels(db, req.organization_id))


@router.post("/material-requests/{request_id}/to-purchase")
def request_to_purchase(request_id: int, user: User = Depends(require("materials.write")), db: Session = Depends(get_db)):
    """Недостающее по заявке отправить в закупку: создаётся закупка со статусом «нужно купить»."""
    req = _own_request(db, user, request_id)
    shortage = req.quantity - req.issued
    if req.status not in OPEN_REQUEST or shortage <= 0:
        raise HTTPException(status_code=409, detail="nothing_to_buy")
    if req.purchase_id is not None:
        raise HTTPException(status_code=409, detail="purchase_exists")
    purchase = Purchase(organization_id=req.organization_id, project_id=req.project_id, item=req.item, quantity=shortage, unit=req.unit, amount=0, status="request")
    db.add(purchase)
    db.flush()
    req.purchase_id = purchase.id
    req.status = "purchase"
    project = db.get(Project, req.project_id)
    notify.push(db, req.organization_id, notify.people(db, req.organization_id, ("owner", "buyer")),
                f"Нужно купить для «{project.name}»: {req.item}, {float(shortage):g} {req.unit}", project_id=req.project_id, link=f"#/project/{req.project_id}/purchases", except_user=user.id)
    db.commit()
    return {"purchase_id": purchase.id, "quantity": _f(shortage), "request": _request_out(req, _project_names(db, req.organization_id), stock_levels(db, req.organization_id))}


@router.post("/material-requests/{request_id}/cancel")
def cancel_request(request_id: int, user: User = Depends(require("materials.request")), db: Session = Depends(get_db)):
    req = _own_request(db, user, request_id)
    if req.status not in OPEN_REQUEST or req.issued > 0:
        raise HTTPException(status_code=409, detail="request_closed")
    req.status = "cancelled"
    db.commit()
    return _request_out(req, _project_names(db, req.organization_id), stock_levels(db, req.organization_id))


# ---------- поступление закупки на склад ----------

@router.post("/purchases/{purchase_id}/receive", status_code=201)
def receive_purchase(purchase_id: int, payload: ReceiveIn, user: User = Depends(require("materials.write")), db: Session = Depends(get_db)):
    """Закупка приехала: материал ставится на склад (создаётся в справочнике, если его там нет), закупка получает статус «привезли»."""
    purchase = db.get(Purchase, purchase_id)
    if purchase is None or purchase.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="purchase_not_found")
    if purchase.status in ("delivered", "paid"):
        raise HTTPException(status_code=409, detail="already_received")
    name = purchase.item.strip()
    material = next((x for x in db.scalars(select(Material).where(Material.organization_id == user.organization_id)) if x.name.casefold() == name.casefold()), None)
    if material is None:
        material = Material(organization_id=user.organization_id, name=name[:200], unit=(purchase.unit or "шт")[:30])
        db.add(material)
        db.flush()
    price = payload.price
    if price is None:
        price = (purchase.amount / purchase.quantity).quantize(Decimal("0.01")) if purchase.amount and purchase.quantity else Decimal(0)
    mv = _add_movement(
        db, user, material,
        MovementIn(kind="in", quantity=purchase.quantity, price=price, counterparty_id=purchase.counterparty_id, doc_number=payload.doc_number, moved_on=payload.moved_on, note=f"Закупка №{purchase.id}"),
        purchase_id=purchase.id,
    )
    purchase.status = "delivered"
    db.commit()
    return {"material_id": material.id, "movement": _movement_out(mv, {}), "stock": _material_out(material, stock_levels(db, user.organization_id)[material.id])}


# ---------- расход материалов по объекту ----------

@router.get("/projects/{project_id}/materials")
def project_materials(project_id: int, user: User = Depends(require("materials.read")), db: Session = Depends(get_db)):
    """Что выдано на объект и на какую сумму. Если есть утверждённая смета с материалами из справочника, рядом плановое количество."""
    project = own_project(db, user, project_id)
    materials = {m.id: m for m in db.scalars(select(Material).where(Material.organization_id == project.organization_id))}
    used: dict[int, dict] = {}
    for mv in db.scalars(select(StockMovement).where(StockMovement.project_id == project.id, StockMovement.kind == "out")):
        row = used.setdefault(mv.material_id, {"quantity": Decimal(0), "cost": Decimal(0)})
        row["quantity"] += mv.quantity
        row["cost"] += mv.quantity * mv.price
    plan: dict[int, Decimal] = {}
    approved = db.scalar(select(Estimate).where(Estimate.project_id == project.id, Estimate.status == "approved").order_by(Estimate.id.desc()))
    if approved is not None:
        for item in db.scalars(select(EstimateItem).where(EstimateItem.estimate_id == approved.id, EstimateItem.material_id.is_not(None))):
            plan[item.material_id] = plan.get(item.material_id, Decimal(0)) + item.quantity
    rows = []
    for material_id in sorted(set(used) | set(plan), key=lambda i: materials[i].name if i in materials else ""):
        m = materials.get(material_id)
        if m is None:
            continue
        fact = used.get(material_id, {"quantity": Decimal(0), "cost": Decimal(0)})
        planned = plan.get(material_id)
        rows.append({
            "material_id": material_id, "name": m.name, "unit": m.unit, "issued": _f(fact["quantity"]), "cost": _f(fact["cost"]),
            "planned": _f(planned) if planned is not None else None, "over_plan": bool(planned is not None and fact["quantity"] > planned),
        })
    requests = [r for r in db.scalars(select(MaterialRequest).where(MaterialRequest.project_id == project.id, MaterialRequest.status.in_(OPEN_REQUEST)))]
    return {"items": rows, "total_cost": _f(sum((used[i]["cost"] for i in used), Decimal(0))), "open_requests": len(requests)}
