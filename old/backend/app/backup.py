"""Резервные копии: база и файлы одним архивом, проверка целостности, хранение N последних.

Запуск (из cron, от пользователя приложения):
    python -m app.backup create            # сделать копию, проверить, удалить старые
    python -m app.backup verify ФАЙЛ       # проверить любой архив
    python -m app.backup restore ФАЙЛ КУДА # распаковать в НОВУЮ папку (живую базу не трогает)

Работает с SQLite. Для PostgreSQL нужен pg_dump, здесь он не используется: команда остановится с понятным текстом.
"""
import argparse
import json
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import config

KEEP_DAILY = 14
KEEP_WEEKLY = 8
MIN_FREE_BYTES = 500 * 1024 * 1024
KEY_TABLES = ("organizations", "users", "projects", "documents", "deals", "payments")


class BackupError(RuntimeError):
    pass


def sqlite_path() -> Path:
    url = config.DATABASE_URL
    if not url.startswith("sqlite:///"):
        raise BackupError("Резервные копии умеют только SQLite. Для PostgreSQL используйте pg_dump.")
    return Path(url.removeprefix("sqlite:///")).resolve()


def _table_counts(db_file: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        existing = {r[0] for r in con.execute("select name from sqlite_master where type = 'table'")}
        return {t: con.execute(f'select count(*) from "{t}"').fetchone()[0] for t in KEY_TABLES if t in existing}
    finally:
        con.close()


def _integrity(db_file: Path) -> None:
    con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        result = con.execute("pragma integrity_check").fetchall()
    finally:
        con.close()
    if result != [("ok",)]:
        raise BackupError(f"База в копии повреждена: {result[:3]}")


def create(dest_dir: Path, now: datetime | None = None) -> Path:
    source = sqlite_path()
    if not source.exists():
        raise BackupError(f"Нет файла базы: {source}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest_dir).free
    if free < MIN_FREE_BYTES:
        raise BackupError(f"Мало места на диске ({free // 2**20} МБ), копия не сделана")

    now = now or datetime.now(timezone.utc)
    name = f"stroy-{now:%Y%m%d-%H%M%S}.tar.gz"
    final = dest_dir / name
    partial = dest_dir / (name + ".part")

    with tempfile.TemporaryDirectory(dir=dest_dir) as tmp:
        tmp_db = Path(tmp) / "stroy.db"
        # Копия через API SQLite безопасна, даже когда приложение пишет в базу.
        src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        dst = sqlite3.connect(tmp_db)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        _integrity(tmp_db)
        counts = _table_counts(tmp_db)

        manifest = {"created_at": now.isoformat(), "tables": counts}
        manifest_file = Path(tmp) / "manifest.json"
        manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        storage = Path(config.STORAGE_DIR)
        with tarfile.open(partial, "w:gz") as tar:
            tar.add(tmp_db, arcname="stroy.db")
            tar.add(manifest_file, arcname="manifest.json")
            if storage.exists():
                tar.add(storage, arcname="storage")
    partial.rename(final)
    verify(final)
    prune(dest_dir)
    return final


def verify(archive: Path) -> dict:
    """Распаковывает архив во временную папку и проверяет, что базу можно открыть и она целая."""
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            _safe_extract(tar, Path(tmp))
        db_file = Path(tmp) / "stroy.db"
        if not db_file.exists():
            raise BackupError("В архиве нет stroy.db")
        _integrity(db_file)
        manifest = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
        if _table_counts(db_file) != manifest["tables"]:
            raise BackupError("Число записей в копии не совпало с записанным при создании")
        return manifest


def restore(archive: Path, target: Path) -> Path:
    """Распаковывает копию в новую папку. Подмену живой базы делает человек, осознанно."""
    if target.exists() and any(target.iterdir()):
        raise BackupError(f"Папка {target} не пустая. Укажите новую, чтобы ничего не затереть")
    verify(archive)
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        _safe_extract(tar, target)
    return target


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    """Не даёт архиву записать файлы за пределы папки (../ и абсолютные пути)."""
    base = dest.resolve()
    for member in tar.getmembers():
        target = (dest / member.name).resolve()
        if base != target and base not in target.parents:
            raise BackupError(f"Опасный путь в архиве: {member.name}")
        if member.issym() or member.islnk():
            raise BackupError(f"Ссылки в архиве не поддерживаются: {member.name}")
    tar.extractall(dest, filter="data")


def prune(dest_dir: Path, keep_daily: int = KEEP_DAILY, keep_weekly: int = KEEP_WEEKLY) -> list[Path]:
    """Оставляет последние keep_daily копий и по одной за каждую из keep_weekly недель. Остальное удаляет."""
    archives = sorted(dest_dir.glob("stroy-*.tar.gz"), reverse=True)

    def stamp(path: Path) -> datetime:
        return datetime.strptime(path.name[6:21], "%Y%m%d-%H%M%S")

    keep = set(archives[:keep_daily])
    weeks_seen: dict[tuple[int, int], Path] = {}
    for path in reversed(archives):  # от старых к новым: в неделе остаётся самая ранняя копия
        week = stamp(path).isocalendar()[:2]
        weeks_seen.setdefault(week, path)
    newest_weeks = sorted(weeks_seen, reverse=True)[:keep_weekly]
    keep.update(weeks_seen[w] for w in newest_weeks)

    removed = []
    for path in archives:
        if path not in keep:
            path.unlink()
            removed.append(path)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.backup")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--to", default=str(Path(config.STORAGE_DIR).resolve().parent / "backups"))
    v = sub.add_parser("verify")
    v.add_argument("archive")
    r = sub.add_parser("restore")
    r.add_argument("archive")
    r.add_argument("target")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            path = create(Path(args.to))
            print(f"OK {path} ({path.stat().st_size // 1024} КБ)")
        elif args.cmd == "verify":
            manifest = verify(Path(args.archive))
            print("OK", json.dumps(manifest["tables"], ensure_ascii=False))
        else:
            print("OK", restore(Path(args.archive), Path(args.target)))
    except BackupError as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
