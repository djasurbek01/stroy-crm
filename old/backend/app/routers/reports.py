"""Фото- и видеоотчёты по этапам. Файл проверяется по содержимому, а не по имени; места на диске мало,
поэтому есть предел на размер файла и на всю организацию."""
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, ratelimit, storage
from ..activity import log_event
from ..access import own_project
from ..deps import get_db
from ..models import Project, User
from ..permissions import require
from ..site_models import SiteReport, WorkStage

router = APIRouter(tags=["reports"])

MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_VIDEO_BYTES = 25 * 1024 * 1024
ORG_LIMIT_BYTES = 1536 * 1024 * 1024  # 1,5 ГБ отчётов на организацию


def sniff(data: bytes) -> tuple[str, str, str] | None:
    """По первым байтам определяет (вид, расширение, mime). Подделать имя файла проще, чем содержимое."""
    if data.startswith(b"\xff\xd8\xff"):
        return "photo", ".jpg", "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "photo", ".png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "photo", ".webp", "image/webp"
    if data[4:8] == b"ftyp":
        return "video", ".mp4", "video/mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", ".webm", "video/webm"
    return None


def report_out(report: SiteReport, public_prefix: str | None = None) -> dict:
    url = f"{public_prefix}/{report.id}/file" if public_prefix else f"/reports/{report.id}/file"
    return {
        "id": report.id,
        "stage_id": report.stage_id,
        "kind": report.kind,
        "caption": report.caption,
        "author": report.author,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "url": url,
    }


def project_reports(db: Session, project_id: int, stage_id: int | None = None) -> list[SiteReport]:
    query = select(SiteReport).where(SiteReport.project_id == project_id)
    if stage_id is not None:
        query = query.where(SiteReport.stage_id == stage_id)
    return list(db.scalars(query.order_by(SiteReport.created_at.desc(), SiteReport.id.desc())))


def _own_report(db: Session, user: User, report_id: int) -> SiteReport:
    report = db.get(SiteReport, report_id)
    if report is None or report.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="report_not_found")
    return report


def _serve(report: SiteReport) -> FileResponse:
    path = storage.full_path(report.path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="report_not_found")
    return FileResponse(path, media_type=report.mime, headers={"Content-Disposition": "inline", "Cache-Control": "private, max-age=3600"})


@router.get("/projects/{project_id}/reports")
def list_reports(project_id: int, stage_id: int | None = None, user: User = Depends(require("reports.read")), db: Session = Depends(get_db)):
    own_project(db, user, project_id)
    return [report_out(r) for r in project_reports(db, project_id, stage_id)]


@router.post("/projects/{project_id}/reports", status_code=201)
def upload_report(
    project_id: int,
    file: UploadFile = File(...),
    stage_id: int | None = Form(default=None),
    caption: str = Form(default="", max_length=300),
    user: User = Depends(require("reports.write")),
    db: Session = Depends(get_db),
):
    project = own_project(db, user, project_id)
    if stage_id is not None:
        stage = db.get(WorkStage, stage_id)
        if stage is None or stage.project_id != project.id:
            raise HTTPException(status_code=404, detail="stage_not_found")
    data = file.file.read(MAX_VIDEO_BYTES + 1)
    if not data:
        raise HTTPException(status_code=422, detail="file_empty")
    found = sniff(data[:16])
    if found is None:
        raise HTTPException(status_code=422, detail="report_type_not_allowed")
    kind, extension, mime = found
    if kind == "photo" and len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="photo_too_large")
    if kind == "video" and len(data) > MAX_VIDEO_BYTES:
        raise HTTPException(status_code=413, detail="video_too_large")
    used = db.scalar(select(func.coalesce(func.sum(SiteReport.size), 0)).where(SiteReport.organization_id == project.organization_id))
    if used + len(data) > ORG_LIMIT_BYTES:
        raise HTTPException(status_code=507, detail="reports_storage_full")
    path = storage.save_bytes(project.organization_id, extension, data)
    report = SiteReport(
        organization_id=project.organization_id, project_id=project.id, stage_id=stage_id, kind=kind, path=path, mime=mime,
        size=len(data), caption=caption.strip(), author=user.name,
    )
    db.add(report)
    what = "фото" if kind == "photo" else "видео"
    log_event(db, project.organization_id, project.id, "report", f"Добавлено {what}" + (f": {report.caption}" if report.caption else ""), user.name)
    db.commit()
    return report_out(report)


@router.get("/reports/{report_id}/file")
def report_file(report_id: int, user: User = Depends(require("reports.read")), db: Session = Depends(get_db)):
    return _serve(_own_report(db, user, report_id))


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(report_id: int, user: User = Depends(require("reports.write")), db: Session = Depends(get_db)):
    report = _own_report(db, user, report_id)
    path = storage.full_path(report.path)
    db.delete(report)
    db.commit()
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass  # запись удалена, а остаток файла уберёт чистка диска


@router.get("/public/customer/{token}/reports/{report_id}/file")
def customer_report_file(token: str, report_id: int, request: Request, db: Session = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    ratelimit.check(db, "customer:file", ip, 1200, timedelta(hours=1))
    ratelimit.hit(db, "customer:file", ip)
    db.commit()
    project = db.scalar(select(Project).where(Project.customer_token == token)) if token and len(token) <= 60 else None
    report = db.get(SiteReport, report_id) if project else None
    if project is None or report is None or report.project_id != project.id:
        raise HTTPException(status_code=404, detail="report_not_found")
    return _serve(report)
