import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import config, telegram
from ..deps import current_user, get_db
from ..models import User

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.get("/status")
def status(user: User = Depends(current_user)):
    return {"enabled": telegram.enabled(), "linked": user.telegram_chat_id is not None}


@router.post("/link")
def create_link(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not telegram.enabled():
        raise HTTPException(status_code=503, detail="telegram_not_configured")
    code = secrets.token_urlsafe(9)
    user.telegram_link_code = code
    db.commit()
    return {"link": f"https://t.me/{config.TG_BOT}?start={code}"}


@router.delete("/link", status_code=204)
def unlink(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.telegram_chat_id = None
    user.telegram_link_code = None
    db.commit()
