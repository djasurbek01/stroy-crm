import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit, config, mailer, ratelimit
from ..deps import current_user, get_db
from ..models import Organization, User
from ..permissions import caps_for
from ..schemas import LoginIn, RegisterIn, UserOut
from ..sec_models import PasswordReset
from ..security import check_password_strength, create_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_LIMIT_EMAIL = 5
LOGIN_LIMIT_IP = 30
RESET_TTL = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _user_out(db: Session, user: User) -> UserOut:
    org = db.get(Organization, user.organization_id)
    return UserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        role=user.role,
        organization_id=user.organization_id,
        plan=org.plan,
        can=caps_for(user.role),
    )


def _set_cookie(response: Response, user: User) -> None:
    response.set_cookie(
        "token",
        create_token(user.id, user.token_version),
        httponly=True,
        secure=config.PRODUCTION,
        samesite="lax",
        max_age=config.TOKEN_HOURS * 3600,
    )


def _weak(password: str, email: str) -> None:
    problem = check_password_strength(password, email)
    if problem:
        raise HTTPException(status_code=422, detail="weak_password")


@router.get("/config")
def public_config():
    """Что включено на сервере: интерфейс подстраивает экраны входа."""
    return {"email_reset": mailer.configured()}


@router.post("/register", response_model=UserOut, status_code=201)
def register(payload: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "register:ip", ip, 10, timedelta(hours=1))
    email = payload.email.lower()
    _weak(payload.password, email)
    if db.scalar(select(User).where(User.email == email)):
        ratelimit.hit(db, "register:ip", ip)
        db.commit()
        raise HTTPException(status_code=409, detail="email_taken")
    org = Organization(name=payload.org_name)
    db.add(org)
    db.flush()
    user = User(
        organization_id=org.id,
        email=email,
        password_hash=hash_password(payload.password),
        name=payload.name,
        role="owner",
    )
    db.add(user)
    ratelimit.hit(db, "register:ip", ip)
    db.flush()
    audit.log(db, user, "create", "organization", org.id, f"Зарегистрирована организация «{org.name}»")
    db.commit()
    _set_cookie(response, user)
    return _user_out(db, user)


@router.post("/login", response_model=UserOut)
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = payload.email.lower()
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "login:email", email, LOGIN_LIMIT_EMAIL, LOGIN_WINDOW)
    ratelimit.check(db, "login:ip", ip, LOGIN_LIMIT_IP, LOGIN_WINDOW)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        ratelimit.hit(db, "login:email", email)
        ratelimit.hit(db, "login:ip", ip)
        if user is not None:
            audit.log(db, user, "login_failed", "user", user.id, "Неудачная попытка входа", ip=ip)
        db.commit()
        raise HTTPException(status_code=401, detail="bad_credentials")
    ratelimit.clear(db, "login:email", email)
    db.commit()
    _set_cookie(response, user)
    return _user_out(db, user)


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie("token")


@router.post("/logout-all", status_code=204)
def logout_all(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Завершает вход на всех устройствах, кроме этого."""
    user.token_version += 1
    audit.log(db, user, "update", "user", user.id, "Выход со всех устройств")
    db.commit()
    _set_cookie(response, user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _user_out(db, user)


class PasswordChange(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=64)


@router.post("/password", status_code=204)
def change_password(
    payload: PasswordChange,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "password:user", str(user.id), 5, LOGIN_WINDOW)
    if not verify_password(payload.old_password, user.password_hash):
        ratelimit.hit(db, "password:user", str(user.id))
        db.commit()
        raise HTTPException(status_code=403, detail="wrong_password")
    _weak(payload.new_password, user.email)
    user.password_hash = hash_password(payload.new_password)
    user.token_version += 1  # все прежние входы перестают работать
    audit.log(db, user, "update", "user", user.id, "Пароль изменён", ip=ip)
    db.commit()
    _set_cookie(response, user)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=8, max_length=64)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("/forgot", status_code=202)
def forgot(payload: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Ответ всегда один и тот же, чтобы по нему нельзя было узнать, есть ли такая почта."""
    email = payload.email.lower()
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "forgot:ip", ip, 10, timedelta(hours=1))
    ratelimit.hit(db, "forgot:ip", ip)
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and mailer.configured() and ratelimit.count(db, "forgot:email", email, timedelta(hours=1)) < 3:
        ratelimit.hit(db, "forgot:email", email)
        token = secrets.token_urlsafe(32)
        db.add(PasswordReset(user_id=user.id, token_hash=_hash(token), expires_at=_now() + RESET_TTL))
        db.commit()
        link = f"{config.BASE_URL}/#/reset/{token}"
        mailer.sender(
            user.email,
            "Сброс пароля в Стройке",
            f"Здравствуйте, {user.name}!\n\nЧтобы задать новый пароль, откройте ссылку (действует 1 час):\n{link}\n\n"
            "Если вы не просили сброс, просто проигнорируйте это письмо.",
        )
    else:
        db.commit()
    return {"sent": True}


@router.post("/reset", status_code=204)
def reset(payload: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "reset:ip", ip, 20, timedelta(hours=1))
    row = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == _hash(payload.token)))
    if row is None or row.used_at is not None or row.expires_at < _now():
        ratelimit.hit(db, "reset:ip", ip)
        db.commit()
        raise HTTPException(status_code=400, detail="bad_reset_token")
    user = db.get(User, row.user_id)
    _weak(payload.password, user.email)
    user.password_hash = hash_password(payload.password)
    user.token_version += 1
    row.used_at = _now()
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.id != row.id))
    ratelimit.clear(db, "login:email", user.email)
    audit.log(db, user, "update", "user", user.id, "Пароль сброшен по ссылке из письма", ip=ip)
    db.commit()
    _set_cookie(response, user)
