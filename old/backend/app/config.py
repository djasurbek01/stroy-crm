import os

DEV_SECRET = "dev-secret-change-me"
SECRET_KEY = os.environ.get("STROY_SECRET", DEV_SECRET)
PRODUCTION = os.environ.get("STROY_ENV") == "production"
DATABASE_URL = os.environ.get("STROY_DB", "sqlite:///./stroy.db")
TOKEN_HOURS = 24 * 7
BCRYPT_ROUNDS = int(os.environ.get("STROY_BCRYPT_ROUNDS", "12"))
TRUST_PROXY = os.environ.get("STROY_TRUST_PROXY") == "1"
BASE_URL = os.environ.get("STROY_BASE_URL", "").rstrip("/")
SMTP_HOST = os.environ.get("STROY_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("STROY_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("STROY_SMTP_USER", "")
SMTP_PASS = os.environ.get("STROY_SMTP_PASS", "")
SMTP_FROM = os.environ.get("STROY_SMTP_FROM", "")
AI_KEY = os.environ.get("STROY_AI_KEY", "")
AI_MODEL = os.environ.get("STROY_AI_MODEL", "claude-haiku-5-5")
AI_DAILY_LIMIT = int(os.environ.get("STROY_AI_DAILY_LIMIT", "30"))
TG_TOKEN = os.environ.get("STROY_TG_TOKEN", "")
TG_BOT = os.environ.get("STROY_TG_BOT", "")
STORAGE_DIR = os.environ.get("STROY_STORAGE", "./storage")
MAX_FILE_BYTES = 25 * 1024 * 1024
DOCS_ENABLED = os.environ.get("STROY_DOCS", "1") != "0"  # документация API: /docs и /openapi.json

def check_settings() -> None:
    """В боевом режиме нельзя стартовать с секретом по умолчанию."""
    if PRODUCTION and SECRET_KEY == DEV_SECRET:
        raise RuntimeError("STROY_SECRET must be set when STROY_ENV=production")


PLAN_LIMITS = {
    "start": {"projects": 3, "users": 5, "pipelines": 1},
    "business": {"projects": 100, "users": 100, "pipelines": 20},
}
