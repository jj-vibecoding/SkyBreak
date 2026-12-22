"""Tests for migration v18 — index for the turnaround return-leg lookup.

``find_short_trips`` matches return legs with ``WHERE to_icao = ?``. No existing
index leads with ``to_icao`` (``idx_fluege_matching`` starts with
``airport_icao``), so that lookup did a full table scan.
"""
import sqlite3

import pytest

from skybreak import db_migrate


@pytest.fixture()
def migrated(tmp_path):
    path = str(tmp_path / "v18.db")
    db_migrate.apply_migrations(path)
    return path


def _indexes(path):
    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    conn.close()
    return {r[0] for r in rows}


def test_schema_version_is_18(migrated):
    conn = sqlite3.connect(migrated)
    version = db_migrate.get_current_version(conn)
    conn.close()

    assert version == 18


def test_to_icao_index_exists(migrated):
    assert "idx_flights_to_departure" in _indexes(migrated)


def test_return_leg_query_uses_the_index(migrated):
    """The query the review flagged as a full scan must now use an index."""
    conn = sqlite3.connect(migrated)
    plan = conn.execute(
        "EXPLAIN QUERY PLAN "
        "SELECT departure_time FROM flights WHERE to_icao = ? AND departure_time >= ?",
        ("EDDF", "2026-01-01"),
    ).fetchall()
    conn.close()

    detail = " ".join(str(row) for row in plan)
    assert "SCAN flights" not in detail, f"still doing a full scan: {detail}"


def test_migration_is_idempotent(migrated):
    """Re-applying must not change the version or duplicate the index."""
    before = _indexes(migrated)
    db_migrate.apply_migrations(migrated)
    db_migrate.apply_migrations(migrated)

    conn = sqlite3.connect(migrated)
    version = db_migrate.get_current_version(conn)
    rows = conn.execute("SELECT COUNT(*) FROM db_version").fetchone()
    conn.close()

    assert version == 18
    assert rows[0] == 1
    assert _indexes(migrated) == before


def test_index_is_usable_with_data(migrated):
    """Sanity check that the index works on a populated table."""
    conn = sqlite3.connect(migrated)
    conn.execute(
        "INSERT INTO flights (airport_icao, to_icao, departure_time, flight_number) "
        "VALUES ('EDDF', 'EDDF', '2026-03-01 10:00', 'LH123')"
    )
    conn.commit()

    row = conn.execute(
        "SELECT flight_number FROM flights WHERE to_icao = ?", ("EDDF",)
    ).fetchone()
    conn.close()

    assert row[0] == "LH123"
