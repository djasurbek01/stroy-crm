from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import config
from ..crm_engine import ensure_default
from ..crm_models import Deal, Pipeline, Stage, StageAutomation
from ..crm_schemas import (
    AutomationIn,
    AutomationOut,
    PipelineIn,
    PipelineOut,
    StageIn,
    StageOrder,
    StageOut,
    StagePatch,
)
from ..permissions import require
from .. import audit
from ..deps import current_user, get_db
from ..models import Organization, User

router = APIRouter(tags=["pipelines"])


def _own_pipeline(db: Session, user: User, pipeline_id: int) -> Pipeline:
    pipeline = db.get(Pipeline, pipeline_id)
    if pipeline is None or pipeline.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="pipeline_not_found")
    return pipeline


def _own_stage(db: Session, user: User, stage_id: int) -> Stage:
    stage = db.get(Stage, stage_id)
    if stage is None or stage.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="stage_not_found")
    return stage


def _out(db: Session, pipelines: list[Pipeline]) -> list[PipelineOut]:
    ids = [p.id for p in pipelines]
    stages = db.scalars(
        select(Stage).where(Stage.pipeline_id.in_(ids)).order_by(Stage.position, Stage.id)
    ).all() if ids else []
    stage_ids = [s.id for s in stages]
    autos: dict[int, list[StageAutomation]] = {}
    if stage_ids:
        for a in db.scalars(select(StageAutomation).where(StageAutomation.stage_id.in_(stage_ids)).order_by(StageAutomation.id)):
            autos.setdefault(a.stage_id, []).append(a)
    result = []
    for p in pipelines:
        result.append(
            PipelineOut(
                id=p.id,
                name=p.name,
                position=p.position,
                stages=[
                    StageOut(
                        id=s.id,
                        name=s.name,
                        position=s.position,
                        kind=s.kind,
                        automations=[AutomationOut.model_validate(a) for a in autos.get(s.id, [])],
                    )
                    for s in stages
                    if s.pipeline_id == p.id
                ],
            )
        )
    return result


@router.get("/pipelines", response_model=list[PipelineOut])
def list_pipelines(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_default(db, user.organization_id)
    pipelines = db.scalars(
        select(Pipeline).where(Pipeline.organization_id == user.organization_id).order_by(Pipeline.position, Pipeline.id)
    ).all()
    return _out(db, list(pipelines))


@router.post("/pipelines", response_model=PipelineOut, status_code=201)
def create_pipeline(payload: PipelineIn, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    ensure_default(db, user.organization_id)
    org = db.get(Organization, user.organization_id)
    count = db.scalar(select(func.count()).select_from(Pipeline).where(Pipeline.organization_id == org.id))
    if count >= config.PLAN_LIMITS[org.plan]["pipelines"]:
        raise HTTPException(status_code=403, detail="pipeline_limit_reached")
    pipeline = Pipeline(organization_id=org.id, name=payload.name.strip(), position=count)
    db.add(pipeline)
    db.flush()
    for position, (name, kind) in enumerate([("Новая", "open"), ("В работе", "open"), ("Успешно", "won"), ("Отказ", "lost")]):
        db.add(Stage(organization_id=org.id, pipeline_id=pipeline.id, name=name, position=position, kind=kind))
    db.commit()
    return _out(db, [pipeline])[0]


@router.patch("/pipelines/{pipeline_id}", response_model=PipelineOut)
def rename_pipeline(pipeline_id: int, payload: PipelineIn, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    pipeline = _own_pipeline(db, user, pipeline_id)
    pipeline.name = payload.name.strip()
    db.commit()
    return _out(db, [pipeline])[0]


@router.delete("/pipelines/{pipeline_id}", status_code=204)
def delete_pipeline(pipeline_id: int, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    pipeline = _own_pipeline(db, user, pipeline_id)
    total = db.scalar(select(func.count()).select_from(Pipeline).where(Pipeline.organization_id == user.organization_id))
    if total <= 1:
        raise HTTPException(status_code=409, detail="last_pipeline")
    if db.scalar(select(func.count()).select_from(Deal).where(Deal.pipeline_id == pipeline.id)):
        raise HTTPException(status_code=409, detail="pipeline_has_deals")
    stage_ids = [s.id for s in db.scalars(select(Stage).where(Stage.pipeline_id == pipeline.id))]
    if stage_ids:
        db.execute(delete(StageAutomation).where(StageAutomation.stage_id.in_(stage_ids)))
        db.execute(delete(Stage).where(Stage.id.in_(stage_ids)))
    db.delete(pipeline)
    db.commit()


@router.post("/pipelines/{pipeline_id}/stages", response_model=StageOut, status_code=201)
def add_stage(pipeline_id: int, payload: StageIn, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    pipeline = _own_pipeline(db, user, pipeline_id)
    last = db.scalar(select(func.max(Stage.position)).where(Stage.pipeline_id == pipeline.id))
    stage = Stage(
        organization_id=user.organization_id,
        pipeline_id=pipeline.id,
        name=payload.name.strip(),
        kind=payload.kind,
        position=(last if last is not None else -1) + 1,
    )
    db.add(stage)
    db.commit()
    return StageOut(id=stage.id, name=stage.name, position=stage.position, kind=stage.kind)


@router.patch("/stages/{stage_id}", response_model=StageOut)
def patch_stage(stage_id: int, payload: StagePatch, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    stage = _own_stage(db, user, stage_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(stage, field, value.strip() if isinstance(value, str) else value)
    db.commit()
    return StageOut(id=stage.id, name=stage.name, position=stage.position, kind=stage.kind)


@router.post("/pipelines/{pipeline_id}/stages/order", response_model=PipelineOut)
def reorder_stages(pipeline_id: int, payload: StageOrder, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    pipeline = _own_pipeline(db, user, pipeline_id)
    stages = {s.id: s for s in db.scalars(select(Stage).where(Stage.pipeline_id == pipeline.id))}
    if sorted(payload.ids) != sorted(stages):
        raise HTTPException(status_code=422, detail="bad_stage_order")
    for position, stage_id in enumerate(payload.ids):
        stages[stage_id].position = position
    db.commit()
    return _out(db, [pipeline])[0]


@router.delete("/stages/{stage_id}", status_code=204)
def delete_stage(stage_id: int, user: User = Depends(require("pipelines.admin")), db: Session = Depends(get_db)):
    stage = _own_stage(db, user, stage_id)
    if db.scalar(select(func.count()).select_from(Deal).where(Deal.stage_id == stage.id)):
        raise HTTPException(status_code=409, detail="stage_has_deals")
    remaining = db.scalar(select(func.count()).select_from(Stage).where(Stage.pipeline_id == stage.pipeline_id))
    if remaining <= 1:
        raise HTTPException(status_code=409, detail="last_stage")
    db.execute(delete(StageAutomation).where(StageAutomation.stage_id == stage.id))
    db.delete(stage)
    db.commit()


@router.put("/stages/{stage_id}/automations", response_model=list[AutomationOut])
def set_automations(
    stage_id: int,
    payload: list[AutomationIn],
    user: User = Depends(require("pipelines.admin")),
    db: Session = Depends(get_db),
):
    stage = _own_stage(db, user, stage_id)
    if len(payload) > 10:
        raise HTTPException(status_code=422, detail="too_many_automations")
    db.execute(delete(StageAutomation).where(StageAutomation.stage_id == stage.id))
    rows = [
        StageAutomation(organization_id=user.organization_id, stage_id=stage.id, action=item.action, params=item.params)
        for item in payload
    ]
    db.add_all(rows)
    audit.log(db, user, "update", "stage", stage.id, f"Автоматика этапа «{stage.name}» изменена", actions=[r.action for r in rows])
    db.commit()
    return rows
