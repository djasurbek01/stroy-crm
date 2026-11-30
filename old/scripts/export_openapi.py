"""Выгрузка документации API в файлы: docs/api/openapi.json и docs/api/API.md.

Запуск из папки stroy-crm:  python scripts/export_openapi.py
Файлы собираются из кода приложения. Примеры берутся из backend/app/api_examples.json
(его обновляет scripts/capture_api_examples.py). Тест tests/test_openapi.py следит, чтобы файлы не отстали.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.api_reference import write_all  # noqa: E402
from app.main import app  # noqa: E402

files = write_all(app, ROOT / "docs" / "api")
for name, text in files.items():
    print(f"docs/api/{name}: {len(text.splitlines())} строк")
