import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from . import config

ALLOWED_EXTENSIONS = {
    ".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx", ".xls", ".xlsx", ".dwg", ".txt",
}


def save_upload(organization_id: int, upload: UploadFile) -> tuple[str, str, int]:
    """Сохраняет файл на диск. Возвращает (имя файла, относительный путь, размер)."""
    filename = Path(upload.filename or "file").name
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=422, detail="file_type_not_allowed")
    data = upload.file.read(config.MAX_FILE_BYTES + 1)
    if len(data) > config.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file_too_large")
    if not data:
        raise HTTPException(status_code=422, detail="file_empty")
    return filename, save_bytes(organization_id, extension, data), len(data)


def save_bytes(organization_id: int, extension: str, data: bytes) -> str:
    """Пишет байты в папку организации, возвращает относительный путь."""
    folder = Path(config.STORAGE_DIR) / str(organization_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    (folder / stored_name).write_bytes(data)
    return f"{organization_id}/{stored_name}"


def full_path(stored_path: str) -> Path:
    return Path(config.STORAGE_DIR) / stored_path
