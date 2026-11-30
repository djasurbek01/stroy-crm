"""Защитные заголовки и проверка источника запросов."""
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

from . import config

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; base-uri 'self'; form-action 'self'; "
    "object-src 'none'"
)


def _embeddable(path: str) -> bool:
    return path.startswith("/lead") or path.startswith("/offer")


async def security_middleware(request: Request, call_next):
    path = request.url.path
    if request.method in UNSAFE and not path.startswith("/public/"):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
            return JSONResponse({"detail": "bad_origin"}, status_code=403)

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    if _embeddable(path):
        response.headers.setdefault("Content-Security-Policy", CSP + "; frame-ancestors *")
    else:
        response.headers.setdefault("Content-Security-Policy", CSP + "; frame-ancestors 'none'")
        response.headers.setdefault("X-Frame-Options", "DENY")
    if config.PRODUCTION:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if path.startswith(("/auth", "/home", "/deals", "/documents", "/payments", "/export", "/audit", "/trash", "/company", "/ai", "/leads")):
        response.headers.setdefault("Cache-Control", "no-store")
    elif request.method == "GET" and (path == "/" or path.startswith(("/js/", "/icons/")) or path.endswith((".css", ".html", ".webmanifest", "/sw.js"))):
        # статика проверяется на каждое открытие (быстро, по ETag), чтобы после обновления не висела старая версия
        response.headers["Cache-Control"] = "no-cache"
    return response
