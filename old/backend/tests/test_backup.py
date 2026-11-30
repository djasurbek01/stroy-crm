import json
import sqlite3
import tarfile
from datetime import datetime, timezone

import pytest

from app import backup, config


@pytest.fixture()
def live(tmp_path, monkeypatch):
    """Настоящая SQLite-база с данными и папкой файлов."""
    db = tmp_path / "stroy.db"
    con = sqlite3.connect(db)
    con.executescript(
        "create table organizations (id integer primary key, name text);"
        "create table users (id integer primary key, email text);"
        "insert into organizations values (1, 'ДомоСтрой');"
        "insert into users values (1, 'a@x.ru');"
    )
    con.commit()
    con.close()
    storage = tmp_path / "storage" / "1"
    storage.mkdir(parents=True)
    (storage / "akt.pdf").write_bytes(b"%PDF scan")
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.setattr(config, "STORAGE_DIR", str(tmp_path / "storage"))
    return db


def at(day, hour=3):
    return datetime(2026, 10, day, hour, 0, 0, tzinfo=timezone.utc)


def test_backup_roundtrip_restores_db_and_files(live, tmp_path):
    archive = backup.create(tmp_path / "backups", now=at(15))
    assert archive.name == "stroy-20261015-030000.tar.gz"
    assert backup.verify(archive)["tables"] == {"organizations": 1, "users": 1}

    target = backup.restore(archive, tmp_path / "restored")
    con = sqlite3.connect(target / "stroy.db")
    assert con.execute("select name from organizations").fetchone() == ("ДомоСтрой",)
    con.close()
    assert (target / "storage" / "1" / "akt.pdf").read_bytes() == b"%PDF scan"


def test_backup_works_while_app_keeps_writing(live, tmp_path):
    writer = sqlite3.connect(live)
    writer.execute("begin immediate")
    writer.execute("insert into users values (2, 'b@x.ru')")  # незавершённая запись в другом соединении
    archive = backup.create(tmp_path / "backups", now=at(15))
    writer.rollback()
    writer.close()
    assert backup.verify(archive)["tables"]["users"] == 1


def test_restore_never_overwrites_existing_folder(live, tmp_path):
    archive = backup.create(tmp_path / "backups", now=at(15))
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "keep.txt").write_text("мои данные")
    with pytest.raises(backup.BackupError, match="не пустая"):
        backup.restore(archive, busy)
    assert (busy / "keep.txt").read_text() == "мои данные"


def test_corrupted_archive_is_detected(live, tmp_path):
    archive = backup.create(tmp_path / "backups", now=at(15))
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 0xFF
    archive.write_bytes(bytes(data))
    with pytest.raises(Exception):
        backup.verify(archive)


def test_malicious_archive_cannot_write_outside(live, tmp_path):
    evil = tmp_path / "evil.tar.gz"
    payload = tmp_path / "payload.txt"
    payload.write_text("x")
    with tarfile.open(evil, "w:gz") as tar:
        tar.add(payload, arcname="../escaped.txt")
    with pytest.raises(backup.BackupError, match="Опасный путь"):
        backup.restore(evil, tmp_path / "out")
    assert not (tmp_path / "escaped.txt").exists()


def test_incomplete_backup_leaves_no_half_file(live, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MIN_FREE_BYTES", 10**18)
    with pytest.raises(backup.BackupError, match="Мало места"):
        backup.create(tmp_path / "backups", now=at(15))
    assert list((tmp_path / "backups").glob("*")) == []


def test_prune_keeps_recent_and_one_per_week(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    for day in range(1, 29):  # 28 дней подряд
        (folder / f"stroy-202610{day:02d}-030000.tar.gz").write_bytes(b"x")
    removed = backup.prune(folder, keep_daily=5, keep_weekly=2)
    left = sorted(p.name for p in folder.glob("*.tar.gz"))
    assert {"stroy-20261028-030000.tar.gz", "stroy-20261024-030000.tar.gz"} <= set(left)  # 5 последних
    assert len(left) <= 7 and len(removed) == 28 - len(left)
    assert all(p.name not in left for p in removed)


def test_postgres_is_refused_with_clear_message(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    with pytest.raises(backup.BackupError, match="PostgreSQL"):
        backup.create(tmp_path / "b")


def test_cli_create_and_verify(live, tmp_path, capsys):
    assert backup.main(["create", "--to", str(tmp_path / "cli")]) == 0
    archive = next((tmp_path / "cli").glob("stroy-*.tar.gz"))
    assert backup.main(["verify", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1].removeprefix("OK ")) == {"organizations": 1, "users": 1}


def test_damaged_live_database_is_not_backed_up_as_if_fine(live, tmp_path):
    data = bytearray(live.read_bytes())
    for i in range(100, len(data) - 100, 7):
        data[i] = 0xAB
    live.write_bytes(bytes(data))
    with pytest.raises(Exception):
        backup.create(tmp_path / "backups", now=at(15))
    assert list((tmp_path / "backups").glob("stroy-*.tar.gz")) == []
