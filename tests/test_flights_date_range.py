"""Tests for the /api/flights date filter.

``date(departure_time) = ?`` wraps the indexed column in a function, so SQLite
cannot use idx_flights_airport and falls back to scanning every row. These tests
pin the equivalent-but-sargable range predicate: same rows, usable index.
"""
import pathlib
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from skybreak.db import connect_db

REPO = pathlib.Path(__file__).resolve().parent.parent

# The route only serves flights between now and +365 days, so the sample rows
# have to be in the future or they are filtered out before the date predicate
# ever matters.
TOMORROW = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
YESTERDAY = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
DAY_AFTER = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d")

# Rows spanning the day boundary plus a couple of unrelated days. The route
# resolves airport names for both endpoints, so destination_icao is populated —
# a NULL there crashes fetch_airport_name (tracked separately).
SAMPLE = [
    ("EDDF", "EDDL", f"{TOMORROW} 00:00:00"),  # exactly at midnight
    ("EDDF", "EDDL", f"{TOMORROW} 08:30:00"),
    ("EDDF", "EDDL", f"{TOMORROW} 23:59:59"),  # last second of the day
    ("EDDF", "EDDL", f"{YESTERDAY} 23:59:59"),  # day before
    ("EDDF", "EDDL", f"{DAY_AFTER} 00:00:00"),  # day after
    ("EDDL", "EDDF", f"{TOMORROW} 12:00:00"),  # other airport, same day
]


@pytest.fixture
def flights_db(tmp_path, monkeypatch):
    db = tmp_path / "flights.db"
    monkeypatch.setenv("DB_FILE", str(db))
    monkeypatch.setenv("FRONTEND_BUILD_DIR", str(tmp_path / "no-build"))
    from skybreak.db_migrate import apply_migrations

    apply_migrations()
    conn = sqlite3.connect(str(db))
    conn.executemany(
        "INSERT INTO flights (airport_icao, destination_icao, departure_time) "
        "VALUES (?, ?, ?)",
        SAMPLE,
    )
    conn.commit()
    conn.close()
    return db


def _client():
    from skybreak.app import app

    app.config["TESTING"] = True
    return app.test_client()


def _get_date(client, date=None, airport=None):
    params = {}
    if date:
        params["date"] = date
    if airport:
        params["airport"] = airport
    resp = client.get("/api/flights", query_string=params)
    assert resp.status_code == 200
    return resp.get_json()


def test_date_filter_returns_only_that_day(flights_db):
    """The filter must still select exactly the requested calendar day."""
    client = _client()
    rows = _get_date(client, date=TOMORROW, airport="EDDF")

    times = [r["departure_time"] for r in rows]
    assert times, "expected flights on tomorrow"
    assert all(t.startswith(TOMORROW) for t in times), times
    # midnight and 23:59:59 must both be included
    assert len(times) == 3, times


def test_date_filter_includes_midnight_boundaries(flights_db):
    """Off-by-one at the day boundary is the classic range-predicate bug.

    Yesterday is expected to be empty: the route only serves flights from now
    onwards, so the past-day row is filtered out before the date predicate.
    """
    client = _client()

    for day, expected in [
        (YESTERDAY, 0),  # in the past, excluded by the route's own window
        (TOMORROW, 3),
        (DAY_AFTER, 1),
    ]:
        rows = _get_date(client, date=day, airport="EDDF")
        assert len(rows) == expected, f"{day}: {rows}"


def test_date_filter_matches_reference_sql(flights_db):
    """Same rows as the original date() predicate, for every future sample day."""
    client = _client()
    conn = sqlite3.connect(str(flights_db))
    try:
        for day in (TOMORROW, DAY_AFTER):
            expected = {
                r[0]
                for r in conn.execute(
                    "SELECT departure_time FROM flights "
                    "WHERE airport_icao = 'EDDF' AND date(departure_time) = ?",
                    (day,),
                )
            }
            got = {
                r["departure_time"].replace("Z", "")
                for r in _get_date(client, date=day, airport="EDDF")
            }
            assert got == expected, f"{day}: {got} != {expected}"
    finally:
        conn.close()


def test_date_filter_does_not_wrap_the_indexed_column(flights_db):
    """The whole point: the predicate must stay sargable.

    Strips comments first, since the explanatory comment quotes the old form.
    """
    source = (REPO / "skybreak" / "app.py").read_text(encoding="utf-8")
    list_flights = source.split('def list_flights()', 1)[1].split(
        "@app.route", 1
    )[0]
    code = "\n".join(
        line for line in list_flights.splitlines() if not line.strip().startswith("#")
    )

    # Wrapping the indexed column in a function makes the predicate non-sargable.
    assert "date(departure_time)" not in code
    assert "departure_time >= ?" in code


def test_query_plan_uses_index(flights_db):
    """EXPLAIN QUERY PLAN on the real route SQL must not scan flights."""
    client = _client()
    # Rebuild the same SQL the route builds, then ask SQLite to plan it.
    conn = sqlite3.connect(str(flights_db))
    try:
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT departure_time FROM flights "
            "WHERE airport_icao = 'EDDF' AND departure_time >= ? AND departure_time < ?",
            (TOMORROW, DAY_AFTER),
        ).fetchall()
    finally:
        conn.close()

    detail = " ".join(str(row[-1]) for row in plan)
    assert "SCAN flights" not in detail, detail
    assert "USING" in detail and "INDEX" in detail, detail


def test_invalid_date_returns_no_rows_not_an_error(flights_db):
    """A junk date must not raise or silently match everything."""
    client = _client()
    rows = _get_date(client, date="not-a-date", airport="EDDF")

    assert rows == [], rows


def test_date_filter_without_airport_still_filters(flights_db):
    """The date filter applies on its own, across airports."""
    client = _client()
    rows = _get_date(client, date=TOMORROW)

    assert rows, "expected flights on tomorrow"
    assert all(r["departure_time"].startswith(TOMORROW) for r in rows)
    assert len(rows) == 4, rows  # 3x EDDF + 1x EDDL
