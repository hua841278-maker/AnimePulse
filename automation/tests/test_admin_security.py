import pytest
from pathlib import Path

import auth
import publisher
from fastapi.testclient import TestClient

from api_server import (
    app,
    _mask_ai_settings,
    _resolve_public_txt_path,
    _validate_ai_settings_payload,
)


def test_production_without_admin_whitelist_fails_closed(monkeypatch):
    monkeypatch.setattr(auth, "ADMIN_EMAILS", [])
    monkeypatch.setenv("APP_ENV", "production")

    assert auth.is_admin_email("anyone@example.com") is False


def test_development_without_admin_whitelist_remains_available(monkeypatch):
    monkeypatch.setattr(auth, "ADMIN_EMAILS", [])
    monkeypatch.setenv("APP_ENV", "development")

    assert auth.is_admin_email("developer@example.com") is True


def test_ai_settings_response_masks_secrets():
    masked = _mask_ai_settings({
        "text_model": "model",
        "text_api_key": "secret-text",
        "image_api_key": "secret-image",
        "keys_vault": '{"model":"secret-text"}',
    })

    assert masked["text_api_key"] == "********"
    assert masked["image_api_key"] == "********"
    assert "keys_vault" not in masked


def test_ai_settings_reject_unknown_or_oversized_values():
    with pytest.raises(ValueError):
        _validate_ai_settings_payload({"unexpected": "value"})

    with pytest.raises(ValueError):
        _validate_ai_settings_payload({"text_system_prompt": "x" * 50001})


def test_delete_article_reports_missing_slug(monkeypatch):
    class Cursor:
        rowcount = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, *_args):
            return None

    class Connection:
        def cursor(self):
            return Cursor()

        def commit(self):
            return None

    monkeypatch.setattr(publisher, "get_connection", lambda: Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda _conn: None)

    with pytest.raises(ValueError):
        publisher.delete_article("missing")


def test_public_txt_path_rejects_directory_traversal():
    assert _resolve_public_txt_path("../keys/private") is None
    assert _resolve_public_txt_path(r"..\keys\private") is None
    valid_path = Path(_resolve_public_txt_path("indexnow-key_123"))
    assert valid_path.parts[-2:] == ("public", "indexnow-key_123.txt")


def test_backlink_admin_routes_require_authentication():
    client = TestClient(app)

    response = client.get("/api/admin/backlinks/config")

    assert response.status_code == 401


def test_backlink_config_save_requires_authentication():
    client = TestClient(app)

    response = client.post("/api/admin/backlinks/config", json={
        "platform": "blogger",
        "values": {"BLOGGER_CLIENT_ID": "client-id"},
    })

    assert response.status_code == 401


def test_backlink_generate_requires_article_slug(monkeypatch):
    client = TestClient(app)

    async def fake_admin():
        return {"role": "admin", "email": "admin@example.com"}

    app.dependency_overrides[__import__("api_server").require_admin] = fake_admin
    try:
        response = client.post("/api/admin/backlinks/generate", json={"article": {}})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400


def test_backlink_config_save_masks_values(monkeypatch, tmp_path):
    client = TestClient(app)
    monkeypatch.setenv("BACKLINK_SECRET_PATH", str(tmp_path / "backlink_secrets.json"))

    async def fake_admin():
        return {"role": "admin", "email": "admin@example.com"}

    app.dependency_overrides[__import__("api_server").require_admin] = fake_admin
    try:
        response = client.post("/api/admin/backlinks/config", json={
            "platform": "blogger",
            "values": {
                "BLOGGER_CLIENT_ID": "client-id",
                "BLOGGER_CLIENT_SECRET": "client-secret",
                "BLOGGER_BLOG_ID": "blog-id",
            },
        })
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["platform"]["configured"] is False
    assert "BLOGGER_REFRESH_TOKEN" in data["platform"]["missing"]
    assert "client-secret" not in str(data)


def test_backlink_config_responses_are_not_cached(monkeypatch, tmp_path):
    client = TestClient(app)
    monkeypatch.setenv("BACKLINK_SECRET_PATH", str(tmp_path / "backlink_secrets.json"))

    async def fake_admin():
        return {"role": "admin", "email": "admin@example.com"}

    app.dependency_overrides[__import__("api_server").require_admin] = fake_admin
    try:
        get_response = client.get("/api/admin/backlinks/config")
        post_response = client.post("/api/admin/backlinks/config", json={
            "platform": "blogger",
            "values": {"BLOGGER_REFRESH_TOKEN": "refresh-token"},
        })
    finally:
        app.dependency_overrides.clear()

    assert get_response.headers["cache-control"] == "private, no-store"
    assert post_response.headers["cache-control"] == "private, no-store"
