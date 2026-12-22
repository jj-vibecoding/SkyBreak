"""Regression tests for the settings secret leak.

``GET /api/settings`` used to return every row of the ``settings`` table, which
exposed the Telegram bot token in plaintext. The UI only needs to know *whether*
a token is configured, not its value, so the endpoint now filters
``_SECRET_KEYS`` and reports a boolean instead.
"""
import pytest

from skybreak.app import app
from skybreak.db import connect_db, set_setting


@pytest.fixture()
def client(clean_db):
    app.config.update(TESTING=True)
    return app.test_client()


def _set_token(value="123456:SECRET-TOKEN-VALUE"):
    conn = connect_db()
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                 ("telegram_bot_token", value))
    conn.commit()
    conn.close()


def test_settings_get_does_not_leak_bot_token(client):
    _set_token()
    body = client.get("/api/settings").get_json()

    assert "telegram_bot_token" not in body, "bot token must never be returned"
    # The literal secret must not appear anywhere in the raw payload either.
    assert "SECRET-TOKEN-VALUE" not in client.get("/api/settings").get_data(as_text=True)


def test_settings_get_reports_token_configured(client):
    _set_token()
    body = client.get("/api/settings").get_json()

    assert body.get("telegram_configured") is True


def test_settings_get_reports_token_not_configured(client):
    body = client.get("/api/settings").get_json()

    assert body.get("telegram_configured") is False


def test_settings_get_still_returns_non_secret_settings(client):
    set_setting("price_fetch_interval_hours", "6")
    set_setting("refresh_interval_days", "7")
    _set_token()

    body = client.get("/api/settings").get_json()

    assert body["price_fetch_interval_hours"] == "6"
    assert body["refresh_interval_days"] == "7"


def test_settings_post_still_accepts_bot_token(client):
    """Writing the token must keep working — only reads are filtered."""
    res = client.post("/api/settings", json={"telegram_bot_token": "999:NEW-TOKEN"})

    assert res.status_code == 200
    conn = connect_db()
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?", ("telegram_bot_token",)
    ).fetchone()
    conn.close()
    assert row[0] == "999:NEW-TOKEN"


def test_backup_export_still_filters_secrets(client):
    """Guard the pre-existing behaviour so the two stay consistent."""
    _set_token()
    body = client.get("/api/backup/export").get_json()

    keys = {row.get("key") for row in body.get("settings", [])}
    assert "telegram_bot_token" not in keys
