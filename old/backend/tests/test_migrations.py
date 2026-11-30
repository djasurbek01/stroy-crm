import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

from app.db import Base

BACKEND = Path(__file__).resolve().parent.parent


def run_alembic(db_url, *args):
    env = {**os.environ, "STROY_DB": db_url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND, env=env, capture_output=True, text=True,
    )


def test_migration_matches_models_and_rolls_back(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"

    up = run_alembic(url, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    tables = set(inspect(create_engine(url)).get_table_names())
    expected = set(Base.metadata.tables) | {"alembic_version"}
    assert tables == expected

    for table in Base.metadata.tables.values():
        db_columns = {c["name"] for c in inspect(create_engine(url)).get_columns(table.name)}
        assert db_columns == {c.name for c in table.columns}, table.name

    check = run_alembic(url, "check")
    assert check.returncode == 0, check.stdout + check.stderr

    down = run_alembic(url, "downgrade", "base")
    assert down.returncode == 0, down.stderr
    assert set(inspect(create_engine(url)).get_table_names()) == {"alembic_version"}


def test_upgrade_keeps_existing_documents(tmp_path):
    """Боевая база уже содержит документы: миграция 0002 не должна их потерять."""
    path = tmp_path / "old.db"
    url = f"sqlite:///{path}"
    assert run_alembic(url, "upgrade", "0001").returncode == 0

    con = sqlite3.connect(path)
    con.execute("insert into organizations (id, name, plan, created_at) values (1, 'О', 'start', '2026-10-01')")
    con.execute("insert into users (id, organization_id, email, password_hash, name, role, created_at) values (1, 1, 'a@x.ru', 'h', 'И', 'owner', '2026-10-01')")
    con.execute("insert into projects (id, organization_id, name, address, status, is_demo, created_at) values (1, 1, 'Дом', '', 'planning', 0, '2026-10-01')")
    con.execute("insert into documents (id, organization_id, project_id, title, doc_type, status, version, created_by, created_at) values (1, 1, 1, 'Старый акт', 'act', 'draft', 1, 1, '2026-10-01')")
    con.commit()
    con.close()

    up = run_alembic(url, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    con = sqlite3.connect(path)
    row = con.execute("select title, number, amount from documents").fetchone()
    con.close()
    assert row == ("Старый акт", "", None)


def test_no_migration_uses_unnamed_constraints():
    """Безымянное ограничение на SQLite не откатить и не изменить: такую миграцию нельзя принимать."""
    import re

    bad = []
    for path in sorted((BACKEND / "migrations" / "versions").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"(create_unique_constraint|create_foreign_key|create_check_constraint|drop_constraint)\(\s*None", text):
            bad.append(f"{path.name}: {match.group(0)}")
    assert bad == [], bad
