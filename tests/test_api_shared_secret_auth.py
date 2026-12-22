"""Tests for the optional shared-secret API auth.

The secret is configured with the ``SKYBREAK_API_KEY`` environment variable.
When it is unset or empty the guard is disabled, which keeps local
development and the existing test suite working unchanged.
"""
import importlib

import pytest

from skybreak.db import connect_db


@pytest.fixture()
def with_key(monkeypatch):
    """Enable auth with a known secret."""
    monkeypatch.setenv("SKYBREAK_API_KEY", "s3cr3t-test-key")
    import skybreak.app as app_module
    importlib.reload(app_module)
    app_module.app.config.update(TESTING=True)
    return app_module.app


@pytest.fixture()
def without_key(monkeypatch):
    """Auth disabled (the default)."""
    monkeypatch.delenv("SKYBREAK_API_KEY", raising=False)
    import skybreak.app as app_module
    importlib.reload(app_module)
    app_module.app.config.update(TESTING=True)
    return app_module.app


def _seed_settings():
    conn = connect_db()
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("telegram_bot_token", "123:SECRET"),
    )
    conn.commit()
    conn.close()


# --- auth enabled -----------------------------------------------------------

def test_api_without_key_is_rejected(with_key):
    res = with_key.test_client().get("/api/settings")

    assert res.status_code == 401


def test_api_with_wrong_key_is_rejected(with_key):
    res = with_key.test_client().get("/api/settings", headers={"X-API-Key": "nope"})

    assert res.status_code == 401


def test_api_with_correct_key_is_allowed(with_key):
    _seed_settings()
    res = with_key.test_client().get(
        "/api/settings", headers={"X-API-Key": "s3cr3t-test-key"}
    )

    assert res.status_code == 200


def test_post_endpoints_are_protected_too(with_key):
    res = with_key.test_client().post(
        "/api/settings", json={"price_fetch_interval_hours": "6"}
    )

    assert res.status_code == 401


def test_protected_response_does_not_leak_data(with_key):
    _seed_settings()
    res = with_key.test_client().get("/api/settings")

    assert "SECRET" not in res.get_data(as_text=True)


def test_static_app_still_loads_without_key(with_key):
    """The SPA shell must stay reachable so it can read the injected key."""
    res = with_key.test_client().get("/")

    assert res.status_code == 200


# --- health endpoint stays reachable for container healthchecks -------------

def test_health_is_reachable_without_key(with_key):
    """The Docker HEALTHCHECK sends no X-API-Key, so /api/health must not
    require one — otherwise the container is reported unhealthy forever."""
    res = with_key.test_client().get("/api/health")

    assert res.status_code == 200


def test_health_returns_payload_without_key(with_key):
    """Exempting the route must not hollow it out."""
    res = with_key.test_client().get("/api/health")

    assert "db_version" in res.get_json()


def test_health_does_not_leak_the_secret(with_key):
    """The exemption must not turn into a way to read the configured key."""
    _seed_settings()
    res = with_key.test_client().get("/api/health")

    assert "s3cr3t-test-key" not in res.get_data(as_text=True)


def test_other_api_routes_stay_protected(with_key):
    """Only /api/health is exempt — the guard must not leak to its neighbours."""
    client = with_key.test_client()

    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/flights").status_code == 401
    assert client.get("/api/backup/export").status_code == 401


def test_health_subpaths_are_not_exempt(with_key):
    """The exemption is the exact path, not a prefix match."""
    res = with_key.test_client().get("/api/health/extra")

    assert res.status_code == 401


def test_index_html_injects_key_when_configured(with_key):
    res = with_key.test_client().get("/")

    assert "s3cr3t-test-key" in res.get_data(as_text=True)


def test_index_html_omits_key_when_unset(without_key):
    res = without_key.test_client().get("/")

    assert "__SKYBREAK_API_KEY__" not in res.get_data(as_text=True)


# --- auth disabled (default) ------------------------------------------------

def test_api_is_open_when_key_unset(without_key):
    res = without_key.test_client().get("/api/settings")

    assert res.status_code == 200


def test_empty_key_disables_auth(monkeypatch):
    monkeypatch.setenv("SKYBREAK_API_KEY", "   ")
    import skybreak.app as app_module
    importlib.reload(app_module)

    res = app_module.app.test_client().get("/api/settings")

    assert res.status_code == 200


def test_key_is_not_echoed_in_any_response(with_key):
    """The secret must not appear in API payloads, only in the SPA shell."""
    _seed_settings()
    res = with_key.test_client().get(
        "/api/settings", headers={"X-API-Key": "s3cr3t-test-key"}
    )

    assert "s3cr3t-test-key" not in res.get_data(as_text=True)
