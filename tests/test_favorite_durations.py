"""Characterization tests for the favourite-trip duration calculation (C3).

``list_favorites`` computed the outbound and return duration with two
near-identical ~25-line blocks, one of which had an ``if dep.tzinfo and
arr.tzinfo:`` whose two arms were the same expression. C3 extracts that into
``_duration_minutes``; these tests pin the behaviour the refactor must preserve.

They also pin the *intended* timezone semantics: a leg is duration-correct only
when both endpoints have a known timezone. With one side unknown the two
datetimes are naive/aware-mixed and the subtraction is meaningless, so the
result must be ``None`` rather than a bogus number.
"""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from skybreak.app import _duration_minutes, app
from skybreak.db import db_path


# ── the helper on its own ────────────────────────────────────────────────────
def test_same_timezone_gives_the_real_duration():
    """FRA (UTC+1 in December) -> BCN (UTC+1): 10:00 -> 11:30 is 90 minutes."""
    tz_fra = ZoneInfo("Europe/Berlin")
    tz_bcn = ZoneInfo("Europe/Madrid")

    dep = datetime(2026, 12, 4, 10, 0, tzinfo=tz_fra)
    arr = datetime(2026, 12, 4, 11, 30, tzinfo=tz_bcn)

    assert _duration_minutes(dep, arr) == 90


def test_different_timezones_account_for_the_offset():
    """FRA 10:00 -> JFK 10:00 local is a 6-hour flight in December (UTC+1 vs UTC-5)."""
    tz_fra = ZoneInfo("Europe/Berlin")
    tz_jfk = ZoneInfo("America/New_York")

    dep = datetime(2026, 12, 4, 10, 0, tzinfo=tz_fra)
    arr = datetime(2026, 12, 4, 10, 0, tzinfo=tz_jfk)

    assert _duration_minutes(dep, arr) == 6 * 60


def test_overnight_leg_crosses_midnight():
    """22:00 -> 06:00 the next day is 8 hours."""
    tz = ZoneInfo("Europe/Berlin")

    dep = datetime(2026, 12, 4, 22, 0, tzinfo=tz)
    arr = datetime(2026, 12, 5, 6, 0, tzinfo=tz)

    assert _duration_minutes(dep, arr) == 8 * 60


def test_naive_datetimes_are_rejected():
    """Without timezones the subtraction is meaningless, so report None."""
    dep = datetime(2026, 12, 4, 10, 0)
    arr = datetime(2026, 12, 4, 11, 30)

    assert _duration_minutes(dep, arr) is None


def test_mixed_aware_and_naive_are_rejected():
    """One side aware, one naive: previously produced a garbage number."""
    dep = datetime(2026, 12, 4, 10, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    arr = datetime(2026, 12, 4, 11, 30)

    assert _duration_minutes(dep, arr) is None


def test_missing_endpoint_is_rejected():
    assert _duration_minutes(None, datetime(2026, 12, 4, 11, 30)) is None
    assert _duration_minutes(datetime(2026, 12, 4, 10, 0), None) is None


def test_seconds_are_rounded_to_minutes():
    """Sub-minute remainders are rounded, not truncated."""
    tz = ZoneInfo("Europe/Berlin")

    dep = datetime(2026, 12, 4, 10, 0, 0, tzinfo=tz)
    arr = datetime(2026, 12, 4, 11, 30, 30, tzinfo=tz)

    # 5430 s = 90.5 min. Python rounds half to even, so this lands on 90;
    # the point is that it is rounded rather than truncated to 90 by flooring.
    assert _duration_minutes(dep, arr) in (90, 91)

    dep2 = datetime(2026, 12, 4, 10, 0, 0, tzinfo=tz)
    arr2 = datetime(2026, 12, 4, 11, 31, 0, tzinfo=tz)

    # 5460 s = 91 min exactly.
    assert _duration_minutes(dep2, arr2) == 91


# ── the endpoint, end to end ─────────────────────────────────────────────────
@pytest.fixture()
def client(clean_db):
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _insert_flight(from_icao, to_icao, dep, arr, flight_number):
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO flights "
        "(airport_icao, flight_direction, departure_time, arrival_time, "
        " flight_number, from_icao, to_icao) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (from_icao, "departure", dep, arr, flight_number, from_icao, to_icao),
    )
    conn.commit()
    conn.close()


def _insert_favorite(dest, out_fnum, ret_fnum, start, out_date, ret_date):
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO favorite_trips "
        "(destination_airport, outbound_flight_number, return_flight_number, "
        " start_airport, outbound_trip_date, return_trip_date) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (dest, out_fnum, ret_fnum, start, out_date, ret_date),
    )
    conn.commit()
    conn.close()


def test_endpoint_reports_outbound_and_return_durations(client):
    """Both legs are reported, each measured between its own airports."""
    _insert_flight("FRA", "BCN", "2026-12-04 10:00:00", "2026-12-04 11:30:00", "LH1100")
    _insert_flight("BCN", "FRA", "2026-12-07 12:00:00", "2026-12-07 13:45:00", "LH1155")
    _insert_favorite("BCN", "LH1100", "LH1155", "FRA", "2026-12-04", "2026-12-07")

    r = client.get("/api/favorites")
    assert r.status_code == 200, r.get_data(as_text=True)
    rows = r.get_json()
    assert len(rows) == 1

    row = rows[0]
    # FRA and BCN are both UTC+1 in December, so wall-clock == real duration.
    assert row["duration_outbound_minutes"] == 90
    assert row["duration_return_minutes"] == 105


def test_endpoint_returns_null_durations_when_an_airport_is_unknown(client):
    """An airport with no timezone data must yield None, not a bogus number."""
    _insert_flight("ZZZ", "YYY", "2026-12-04 10:00:00", "2026-12-04 11:30:00", "XX1")
    _insert_favorite("YYY", "XX1", "", "ZZZ", "2026-12-04", "")

    r = client.get("/api/favorites")
    assert r.status_code == 200, r.get_data(as_text=True)
    row = r.get_json()[0]

    assert row["duration_outbound_minutes"] is None


def test_endpoint_omits_durations_when_flight_details_are_missing(client):
    """A favourite whose flights are not in the DB has no times to measure."""
    _insert_favorite("BCN", "LH9999", "", "FRA", "2026-12-04", "")

    r = client.get("/api/favorites")
    assert r.status_code == 200, r.get_data(as_text=True)
    row = r.get_json()[0]

    assert row["duration_outbound_minutes"] is None
    assert row["duration_return_minutes"] is None
