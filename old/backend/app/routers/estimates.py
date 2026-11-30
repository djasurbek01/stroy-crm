"""Сметы: позиции по разделам, наценка, скидка, дополнительные расходы, версии, утверждение и сравнение версий.
Изменения не теряются: правка утверждённой сметы это новая версия, прежняя уходит в архив после утверждения новой."""
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import notify
from ..access import own_project
from ..deps import get_db
from ..mgmt_models import BudgetLine, Estimate, EstimateItem, Material
from ..models import User
from ..permissions import require

router = APIRouter(tags=["estimates"])

SECTIONS = ("materials", "work", "equipment", "transport", "subcontract", "other")
SECTION_TO_BUDGET = {"materials": "materials", "work": "labor", "equipment": "equipment", "transport": "transport", "subcontract": "subcontract", "other": "other"}
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Qty = Annotated[Decimal, Field(gt=0, le=1_000_000_000, max_digits=17, decimal_places=3)]
Price = Annotated[Decimal, Field(ge=0, le=100_000_000_000, max_digits=14, decimal_places=2)]
Pct = Annotated[Decimal, Field(ge=0, le=500, max_digits=6, decimal_places=2)]
CENT = Decimal("0.01")


class ItemIn(BaseModel):
    section: Literal["materials", "work", "equipment", "transport", "subcontract", "other"]
    title: Title
    quantity: Qty = Decimal(1)
    unit: str = Field(default="", max_length=30)
    price: Price = Decimal(0)
    material_id: int | None = None  # материал из справочника склада: нужен для сверки плана и расхода


class EstimateIn(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    markup_pct: Pct = Decimal(0)
    discount_pct: Annotated[Decimal, Field(ge=0, le=100, max_digits=6, decimal_places=2)] = Decimal(0)
    extra: Price = Decimal(0)
    note: str = Field(default="", max_length=1000)
    items: list[ItemIn] = Field(default_factory=list, max_length=500)


class EstimateUpdate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    markup_pct: Pct | None = None
    discount_pct: Annotated[Decimal, Field(ge=0, le=100, max_digits=6, decimal_places=2)] | None = None
    extra: Price | None = None
    note: str | None = Field(default=None, max_length=1000)
    items: list[ItemIn] | None = Field(default=None, max_length=500)


class ApplyIn(BaseModel):
    set_contract_value: bool = False  # заодно записать итог сметы как договорную стоимость объекта


def _f(value) -> float:
    return float(value or 0)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def totals(est: Estimate, items: list[EstimateItem]) -> dict:
    """Итоги: стоимость позиций по разделам (себестоимость), наценка, скидка, дополнительные расходы и общая сумма."""
    by_section = {s: Decimal(0) for s in SECTIONS}
    for item in items:
        by_section[item.section] += item.quantity * item.price
    subtotal = sum(by_section.values(), Decimal(0))
    with_markup = subtotal * (1 + est.markup_pct / 100)
    after_discount = with_markup * (1 - est.discount_pct / 100)
    total = (after_discount + est.extra).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "by_section": {s: _f(v.quantize(CENT)) for s, v in by_section.items()},
        "subtotal": _f(subtotal.quantize(CENT)), "markup": _f((with_markup - subtotal).quantize(CENT)),
        "discount": _f((with_markup - after_discount).quantize(CENT)), "extra": _f(est.extra), "total": _f(total),
    }


def _title_taken(db: Session, project_id: int, title: str, except_id: int | None = None) -> bool:
    """Есть ли смета с таким названием. Регистр сравниваем в Python: SQLite понижает регистр только у латиницы."""
    wanted = title.casefold()
    return any(e.id != except_id and e.title.casefold() == wanted for e in db.scalars(select(Estimate).where(Estimate.project_id == project_id)))


def _items(db: Session, est: Estimate) -> list[EstimateItem]:
    return list(db.scalars(select(EstimateItem).where(EstimateItem.estimate_id == est.id).order_by(EstimateItem.position, EstimateItem.id)))


def _out(db: Session, est: Estimate, with_items: bool = True) -> dict:
    items = _items(db, est)
    out = {
        "id": est.id, "project_id": est.project_id, "title": est.title, "version": est.version, "status": est.status,
        "markup_pct": _f(est.markup_pct), "discount_pct": _f(est.discount_pct), "note": est.note, "parent_id": est.parent_id,
        "created_by": est.created_by, "approved_by": est.approved_by, "approved_at": est.approved_at.isoformat() if est.approved_at else None,
        "created_at": est.created_at.isoformat() if est.created_at else None, "items_count": len(items), **totals(est, items),
    }
    if with_items:
        out["items"] = [
            {"id": i.id, "section": i.section, "title": i.title, "quantity": _f(i.quantity), "unit": i.unit, "price": _f(i.price),
             "sum": _f((i.quantity * i.price).quantize(CENT)), "material_id": i.material_id}
            for i in items
        ]
    return out


def _own(db: Session, user: User, estimate_id: int) -> Estimate:
    est = db.get(Estimate, estimate_id)
    if est is None or est.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="estimate_not_found")
    return est


def _write_items(db: Session, user: User, est: Estimate, items: list[ItemIn]) -> None:
    catalog = {m.id for m in db.scalars(select(Material).where(Material.organization_id == user.organization_id))}
    for item in items:
        if item.material_id is not None and item.material_id not in catalog:
            raise HTTPException(status_code=404, detail="material_not_found")
    for old in _items(db, est):
        db.delete(old)
    db.flush()
    for position, item in enumerate(items):
        db.add(EstimateItem(
            organization_id=est.organization_id, estimate_id=est.id, position=position, section=item.section, title=item.title.strip(),
            quantity=item.quantity, unit=item.unit.strip(), price=item.price, material_id=item.material_id,
        ))


@router.get("/projects/{project_id}/estimates")
def list_estimates(project_id: int, user: User = Depends(require("estimates.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    rows = db.scalars(select(Estimate).where(Estimate.project_id == project_id).order_by(Estimate.title, Estimate.version.desc()))
    return [_out(db, e, with_items=False) for e in rows]


@router.post("/projects/{project_id}/estimates", status_code=201)
def create_estimate(project_id: int, payload: EstimateIn, user: User = Depends(require("estimates.write")), db: Session = Depends(get_db)):
    """Новая смета (версия 1). Если смета с таким названием уже есть, используйте «новая версия»."""
    project = own_project(db, user, project_id)
    if _title_taken(db, project.id, payload.title):
        raise HTTPException(status_code=409, detail="estimate_exists")
    est = Estimate(
        organization_id=project.organization_id, project_id=project.id, title=payload.title, version=1, markup_pct=payload.markup_pct,
        discount_pct=payload.discount_pct, extra=payload.extra, note=payload.note.strip(), created_by=user.name,
    )
    db.add(est)
    db.flush()
    _write_items(db, user, est, payload.items)
    db.commit()
    return _out(db, est)


@router.get("/estimates/compare")
def compare(a: int, b: int, user: User = Depends(require("estimates.read")), db: Session = Depends(get_db)):
    """Сравнение двух версий: что добавлено, убрано и изменилось, и насколько изменилась общая стоимость."""
    left, right = _own(db, user, a), _own(db, user, b)
    if left.project_id != right.project_id:
        raise HTTPException(status_code=422, detail="different_projects")

    def keyed(est):
        return {(i.section, i.title.casefold()): i for i in _items(db, est)}

    ka, kb = keyed(left), keyed(right)

    def row(i):
        return {"section": i.section, "title": i.title, "quantity": _f(i.quantity), "unit": i.unit, "price": _f(i.price), "sum": _f(i.quantity * i.price)}

    added = [row(kb[k]) for k in kb if k not in ka]
    removed = [row(ka[k]) for k in ka if k not in kb]
    changed = []
    for k in ka.keys() & kb.keys():
        x, y = ka[k], kb[k]
        if (x.quantity, x.price, x.unit) != (y.quantity, y.price, y.unit):
            changed.append({"section": x.section, "title": y.title, "before": row(x), "after": row(y), "diff": _f(y.quantity * y.price - x.quantity * x.price)})
    ta, tb = totals(left, _items(db, left))["total"], totals(right, _items(db, right))["total"]
    return {
        "a": {"id": left.id, "version": left.version, "status": left.status, "total": ta}, "b": {"id": right.id, "version": right.version, "status": right.status, "total": tb},
        "diff_total": round(tb - ta, 2), "diff_percent": round((tb - ta) / ta * 100, 2) if ta else None,
        "added": added, "removed": removed, "changed": sorted(changed, key=lambda c: c["title"]), "unchanged": len(ka.keys() & kb.keys()) - len(changed),
    }


@router.get("/estimates/{estimate_id}")
def get_estimate(estimate_id: int, user: User = Depends(require("estimates.read")), db: Session = Depends(get_db)):
    return _out(db, _own(db, user, estimate_id))


@router.put("/estimates/{estimate_id}")
def update_estimate(estimate_id: int, payload: EstimateUpdate, user: User = Depends(require("estimates.write")), db: Session = Depends(get_db)):
    """Править можно только черновик. Утверждённую смету меняют новой версией."""
    est = _own(db, user, estimate_id)
    if est.status != "draft":
        raise HTTPException(status_code=409, detail="not_draft")
    changes = payload.model_dump(exclude_unset=True, exclude={"items"})
    if changes.get("title") and _title_taken(db, est.project_id, changes["title"], except_id=est.id):
        raise HTTPException(status_code=409, detail="estimate_exists")
    for key, value in changes.items():
        if value is not None:
            setattr(est, key, value.strip() if isinstance(value, str) else value)
    if payload.items is not None:
        _write_items(db, user, est, payload.items)
    db.commit()
    return _out(db, est)


@router.post("/estimates/{estimate_id}/new-version", status_code=201)
def new_version(estimate_id: int, user: User = Depends(require("estimates.write")), db: Session = Depends(get_db)):
    """Копия сметы как новый черновик: версия растёт, прежняя остаётся как есть."""
    src = _own(db, user, estimate_id)
    latest = db.scalar(select(func.max(Estimate.version)).where(Estimate.project_id == src.project_id, Estimate.title == src.title))
    if db.scalar(select(func.count()).select_from(Estimate).where(Estimate.project_id == src.project_id, Estimate.title == src.title, Estimate.status == "draft")):
        raise HTTPException(status_code=409, detail="draft_exists")
    est = Estimate(
        organization_id=src.organization_id, project_id=src.project_id, title=src.title, version=(latest or 1) + 1, markup_pct=src.markup_pct,
        discount_pct=src.discount_pct, extra=src.extra, note=src.note, parent_id=src.id, created_by=user.name,
    )
    db.add(est)
    db.flush()
    for item in _items(db, src):
        db.add(EstimateItem(organization_id=est.organization_id, estimate_id=est.id, position=item.position, section=item.section, title=item.title,
                            quantity=item.quantity, unit=item.unit, price=item.price, material_id=item.material_id))
    db.commit()
    return _out(db, est)


@router.post("/estimates/{estimate_id}/approve")
def approve(estimate_id: int, user: User = Depends(require("estimates.approve")), db: Session = Depends(get_db)):
    """Утвердить смету. Прежняя утверждённая версия этой сметы уходит в архив."""
    est = _own(db, user, estimate_id)
    if est.status != "draft":
        raise HTTPException(status_code=409, detail="not_draft")
    if not _items(db, est):
        raise HTTPException(status_code=422, detail="empty_estimate")
    for other in db.scalars(select(Estimate).where(Estimate.project_id == est.project_id, Estimate.title == est.title, Estimate.status == "approved")):
        other.status = "archived"
    est.status, est.approved_by, est.approved_at = "approved", user.name, _now()
    notify.push(db, est.organization_id, notify.people(db, est.organization_id, ("pm", "owner", "buyer")), f"Смета «{est.title}» (версия {est.version}) утверждена",
                project_id=est.project_id, link=f"#/project/{est.project_id}/estimates", except_user=user.id)
    db.commit()
    return _out(db, est)


@router.post("/estimates/{estimate_id}/apply-budget")
def apply_budget(estimate_id: int, payload: ApplyIn, user: User = Depends(require("budget.write")), db: Session = Depends(get_db)):
    """Перенести утверждённую смету в бюджет объекта: плановые расходы по статьям берутся из разделов сметы."""
    est = _own(db, user, estimate_id)
    if est.status != "approved":
        raise HTTPException(status_code=409, detail="not_approved")
    parts = totals(est, _items(db, est))
    planned = {category: Decimal(0) for category in ("materials", "labor", "subcontract", "equipment", "transport", "other")}
    for section, amount in parts["by_section"].items():
        planned[SECTION_TO_BUDGET[section]] += Decimal(str(amount))
    planned["other"] += est.extra
    existing = {b.category: b for b in db.scalars(select(BudgetLine).where(BudgetLine.project_id == est.project_id))}
    for category, amount in planned.items():
        if category in existing:
            existing[category].planned = amount
        else:
            db.add(BudgetLine(organization_id=est.organization_id, project_id=est.project_id, category=category, planned=amount))
    project = own_project(db, user, est.project_id)
    if payload.set_contract_value:
        project.contract_value = Decimal(str(parts["total"]))
    db.commit()
    return {"budget": {k: _f(v) for k, v in planned.items()}, "contract_value": _f(project.contract_value)}


@router.delete("/estimates/{estimate_id}", status_code=204)
def delete_estimate(estimate_id: int, user: User = Depends(require("estimates.write")), db: Session = Depends(get_db)):
    est = _own(db, user, estimate_id)
    if est.status != "draft":
        raise HTTPException(status_code=409, detail="not_draft")
    for item in _items(db, est):
        db.delete(item)
    for child in db.scalars(select(Estimate).where(Estimate.parent_id == est.id)):
        child.parent_id = None
    db.flush()  # сначала строки сметы, потом сама смета: иначе ссылка на неё не даст удалить
    db.delete(est)
    db.commit()
