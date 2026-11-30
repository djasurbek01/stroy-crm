from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from . import config


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=config.BCRYPT_ROUNDS)).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_token(user_id: int, version: int = 0) -> str:
    expires = datetime.now(timezone.utc) + timedelta(hours=config.TOKEN_HOURS)
    return jwt.encode({"sub": str(user_id), "v": version, "exp": expires}, config.SECRET_KEY, algorithm="HS256")


def decode_token(token: str) -> tuple[int, int]:
    """Возвращает (id пользователя, версия сессии)."""
    payload = jwt.decode(token, config.SECRET_KEY, algorithms=["HS256"])
    return int(payload["sub"]), int(payload.get("v", 0))


def check_password_strength(password: str, email: str = "") -> str | None:
    """Текст проблемы или None, если пароль подходит."""
    if len(password) < 8:
        return "Пароль не короче 8 символов"
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "В пароле нужны и буквы, и цифры"
    if email and password.lower() == email.lower():
        return "Пароль не должен совпадать с почтой"
    return None
