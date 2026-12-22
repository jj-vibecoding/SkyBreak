"""Regression tests for the backup-import SQL injection.

``POST /api/backup/import`` built its INSERT column list by joining the JSON
keys of the request body straight into SQL. Values were parameterised, but the
*identifiers* were not, so a crafted key could inject arbitrary SQL.

Keys are now validated against the real table schema before use.
"""
import pytest

from skybreak.app import app
from skybreak.db import connect_db


@pytest.fixture()
def client(clean_db):
    app.config.update(TESTING=True)
    return app.test_client()


def _import(client, settings_rows):
    return client.post("/api/backup/import", json={
        "version": 1,
        "airports": [],
        "favorite_trips": [],
        "trip_search_configs": [],
        "settings": settings_rows,
    })


def _settings_rows():
    conn = connect_db()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r[0]: r[1] for r in rows}


def test_legitimate_import_still_works(client):
    res = _import(client, [{"key": "price_fetch_interval_hours", "value": "6"}])

    assert res.status_code == 200
    assert _settings_rows()["price_fetch_interval_hours"] == "6"


def test_import_rejects_injected_column_name(client):
    """The exact payload proven exploitable before the fix."""
    payload = [{
        "key": "a",
        "value) VALUES ('x', ?), ('PWNED_BY_INJECTION', ?) --": "b",
    }]

    res = _import(client, payload)

    assert "PWNED_BY_INJECTION" not in _settings_rows()
    assert _settings_rows().get("key") != "a"


def test_import_rejects_unknown_column(client):
    res = _import(client, [{"key": "a", "value": "b", "evil_column": "c"}])

    assert res.status_code == 400
    assert "evil_column" in res.get_json()["error"]


def test_import_rejects_sql_metacharacter_column(client):
    res = _import(client, [{"key": "a", "value": "b", "value; DROP TABLE settings--": "c"}])

    assert res.status_code == 400
    # Table must survive.
    assert _settings_rows() == {}


def test_table_columns_helper_returns_schema(client):
    # JSON keys are always strings over the wire, so a non-string key cannot
    # reach the route via HTTP. The isinstance() guard in the handler is
    # defensive for direct callers; the helper it relies on is checked here.
    from skybreak.app import _table_columns
    from skybreak.db import connect_db

    conn = connect_db()
    assert _table_columns(conn, "settings") == {"key", "value"}
    conn.close()


def test_import_rejects_empty_column_name(client):
    res = _import(client, [{"key": "a", "value": "b", "": "c"}])

    assert res.status_code == 400


def test_import_ignores_rows_for_unknown_tables(client):
    """A payload key that is not a known user table is skipped, not an error."""
    res = client.post("/api/backup/import", json={
        "version": 1,
        "airports": [],
        "favorite_trips": [],
        "trip_search_configs": [],
        "settings": [{"key": "k", "value": "v"}],
        "not_a_table": [{"a": 1}],
    })

    assert res.status_code == 200
    assert _settings_rows()["k"] == "v"
