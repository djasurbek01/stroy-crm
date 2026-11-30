from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import ai, audit, config
from ..deps import get_db
from ..models import Counterparty, User
from ..permissions import require
from ..sec_models import AiUsage

router = APIRouter(tags=["ai"])


def _today_count(db: Session, org: int) -> int:
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    return db.scalar(select(func.count()).select_from(AiUsage).where(AiUsage.organization_id == org, AiUsage.created_at >= since))


@router.get("/ai/status")
def ai_status(user: User = Depends(require("ai.use")), db: Session = Depends(get_db)):
    used = _today_count(db, user.organization_id)
    return {"enabled": ai.enabled(), "limit": config.AI_DAILY_LIMIT, "left": max(config.AI_DAILY_LIMIT - used, 0)}


@router.post("/documents/recognize")
def recognize_document(file: UploadFile = File(...), user: User = Depends(require("ai.use")), db: Session = Depends(get_db)):
    """Подсказка для формы документа. Файл не сохраняется и ничего не создаётся."""
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="ai_not_configured")
    if _today_count(db, user.organization_id) >= config.AI_DAILY_LIMIT:
        raise HTTPException(status_code=429, detail="ai_limit_reached")
    data = file.file.read(ai.MAX_BYTES + 1)
    try:
        fields, spent = ai.recognize(file.filename or "", data)
        ok = True
    except ai.AiError as exc:
        ok = False
        error = exc
    # попытка засчитывается в лимит, если запрос ушёл к ИИ (то есть он стоил денег)
    if ok or error.code in ("ai_unavailable", "ai_bad_answer"):
        db.add(AiUsage(organization_id=user.organization_id, user_id=user.id, ok=ok, input_tokens=spent["input_tokens"] if ok else 0, output_tokens=spent["output_tokens"] if ok else 0))
        db.commit()
    if not ok:
        status = {"ai_file_type": 422, "file_empty": 422, "file_too_large": 413, "ai_unavailable": 502, "ai_bad_answer": 502}.get(error.code, 500)
        raise HTTPException(status_code=status, detail=error.code)

    match = None
    if fields["counterparty_inn"]:
        match = db.scalar(select(Counterparty).where(Counterparty.organization_id == user.organization_id, Counterparty.inn == fields["counterparty_inn"]))
    if match is None and fields["counterparty_name"]:
        needle = fields["counterparty_name"].casefold()
        for item in db.scalars(select(Counterparty).where(Counterparty.organization_id == user.organization_id)):
            if item.name.casefold() == needle:
                match = item
                break
    audit.log(db, user, "ai", "document", None, "Документ распознан ИИ (подсказка для формы)", tokens=spent["input_tokens"] + spent["output_tokens"])
    db.commit()
    return {**fields, "counterparty_id": match.id if match else None}
