import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.db import Base, configure_engine
from app.main import app


@pytest.fixture(autouse=True)
def storage_dir(tmp_path, monkeypatch):
    from app import config

    monkeypatch.setattr(config, "STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(config, "BCRYPT_ROUNDS", 4)  # быстрее только в тестах
    return tmp_path / "storage"


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    configure_engine(engine, foreign_keys=True)  # связи проверяются строго, как в PostgreSQL
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def make_client(session_factory):
    """Фабрика клиентов с общей тестовой базой. У каждого клиента свои cookie."""
    from app.deps import get_db

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield lambda: TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture()
def client(make_client):
    return make_client()
