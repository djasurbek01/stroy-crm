import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import User
from .security import decode_token


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get("token")
    if not token:
        raise HTTPException(status_code=401, detail="not_authenticated")
    try:
        user_id, version = decode_token(token)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="not_authenticated")
    user = db.get(User, user_id)
    if user is None or user.token_version != version:
        raise HTTPException(status_code=401, detail="not_authenticated")
    db.info["actor"] = (user.id, user.organization_id)
    return user
