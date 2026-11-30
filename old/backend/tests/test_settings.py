import pytest

from app import config


def test_production_requires_real_secret(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTION", True)
    monkeypatch.setattr(config, "SECRET_KEY", config.DEV_SECRET)
    with pytest.raises(RuntimeError):
        config.check_settings()


def test_production_with_secret_is_fine(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTION", True)
    monkeypatch.setattr(config, "SECRET_KEY", "a-long-random-secret")
    config.check_settings()


def test_dev_mode_allows_default_secret(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTION", False)
    monkeypatch.setattr(config, "SECRET_KEY", config.DEV_SECRET)
    config.check_settings()


def test_frontend_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Стройка CRM" in page.text
    assert client.get("/js/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
    assert client.get("/health").json()["status"] == "ok"
