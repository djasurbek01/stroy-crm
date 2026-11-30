import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import audit, biz_models, config, openapi_docs, crm_models, doc_models, fin_models, hr_models, mgmt_models, models, ops_models, sec_models, site_models  # noqa: F401  (регистрирует таблицы и журнал)
from .db import Base, engine
from .web import security_middleware
from .routers import (
    ai_docs,
    analytics,
    auth,
    chat,
    contracts,
    counterparties,
    dashboard,
    deals,
    demo,
    documents,
    estimates,
    expenses,
    export,
    finance,
    home,
    inspections,
    leads,
    lifecycle,
    materials,
    notifications,
    offers,
    payments,
    pipelines,
    portfolio,
    projdocs,
    projects,
    purchases,
    reports,
    site_extras,
    site_tasks,
    stages,
    team,
    telegram_link,
    timesheet,
)


STATIC_DIR = Path(__file__).parent / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.check_settings()
    Base.metadata.create_all(engine)
    yield


app = FastAPI(
    title="Стройка CRM", lifespan=lifespan, docs_url=None, redoc_url=None,
    openapi_url="/openapi.json" if config.DOCS_ENABLED else None,
)
if config.DOCS_ENABLED:
    openapi_docs.install(app)  # свой /docs: Swagger UI из static/swagger, без внешних сайтов
app.middleware("http")(security_middleware)


@app.get("/health")
def health():
    build_file = Path(__file__).parent / "BUILD"
    build = build_file.read_text(encoding="utf-8").strip() if build_file.exists() else "dev"
    return {"status": "ok", "build": build}


app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(counterparties.router)
app.include_router(documents.router)
app.include_router(contracts.router)
app.include_router(purchases.router)
app.include_router(team.router)
app.include_router(dashboard.router)
app.include_router(demo.router)
app.include_router(payments.router)
app.include_router(export.router)
app.include_router(telegram_link.router)


@app.get("/shell-files", include_in_schema=False)
def shell_files():
    """Список файлов оболочки приложения: сервис-воркер кладёт их в кэш при установке."""
    public = {"lead.js", "offer.js", "customer.js"}
    files = ["/", "/style.css", "/manifest.webmanifest"]
    files += sorted(f"/js/{p.relative_to(STATIC_DIR / 'js').as_posix()}" for p in (STATIC_DIR / "js").rglob("*.js") if p.name not in public)
    files += sorted(f"/icons/{p.name}" for p in (STATIC_DIR / "icons").glob("*.png"))
    return files

app.include_router(pipelines.router)
app.include_router(deals.router)
app.include_router(analytics.router)
app.include_router(home.router)
app.include_router(lifecycle.router)
app.include_router(leads.router)
app.include_router(offers.router)
app.include_router(ai_docs.router)
app.include_router(expenses.router)
app.include_router(timesheet.router)
app.include_router(stages.router)
app.include_router(site_tasks.router)
app.include_router(reports.router)
app.include_router(projdocs.router)
app.include_router(chat.router)
app.include_router(inspections.router)
app.include_router(notifications.router)
app.include_router(finance.router)
app.include_router(materials.router)
app.include_router(estimates.router)
app.include_router(portfolio.router)
app.include_router(site_extras.router)

# Интерфейс отдаётся самим приложением. Монтируется последним, чтобы не перекрывать API.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
