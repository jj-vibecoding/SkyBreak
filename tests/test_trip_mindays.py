"""Real coverage for the ``min_trip_days`` filter on ``/api/turnarounds``.

This file used to be a literal placeholder::

    def test_min_trip_days_filter_exists():
        pass

A test with no assertion can never fail, so it only inflated the pass count.
The filter is real — ``find_short_trips`` reads ``min_trip_days`` and drops any
combination shorter than ``min_trip_days * 24`` hours — so it is worth testing
properly.

Fixtures (all outbound from FRA):

  * outbound Fri 2026-12-04 10:00 to BCN
  * return  Mon 2026-12-07 12:00 from BCN  -> 3 days 2 h  (74 h)
  * return  Mon 2026-12-14 12:00 from BCN  -> 10 days 2 h (242 h)

Weekdays are pinned (start_days=4 Fri, end_days=0 Mon) because the endpoint
computes ``(strftime('%w') + 6) % 7``.
"""
import sqlite3

import pytest

from skybreak.app import app
from skybreak.db import db_path


@pytest.fixture()
def client(clean_db):
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _insert_flight(from_icao, to_icao, dt, flight_number):
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO flights "
        "(airport_icao, flight_direction, departure_time, arrival_time, "
        " flight_number, from_icao, to_icao) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (from_icao, "departure", dt, dt, flight_number, from_icao, to_icao),
    )
    conn.commit()
    conn.close()


def _seed():
    _insert_flight("FRA", "BCN", "2026-12-04 10:00:00", "LH1100")
    _insert_flight("BCN", "FRA", "2026-12-07 12:00:00", "LH1155")   # 74 h trip
    _insert_flight("BCN", "FRA", "2026-12-14 12:00:00", "LH1157")   # 242 h trip


def _search(client, **overrides):
    params = {
        "start": "2026-12-01", "end": "2026-12-15",
        "start_airport": "FRA",
        "start_days": "4", "end_days": "0",
        "max_trip_days": "14",
    }
    params.update({k: str(v) for k, v in overrides.items()})
    r = client.get("/api/turnarounds", query_string=params)
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["turnarounds"]


def _trip_days(trip):
    """Duration in days as the endpoint reports it (``dauer_tage``)."""
    return trip["dauer_tage"]


def test_min_trip_days_drops_short_trips(client):
    """With min_trip_days=5 the 3-day trip must disappear."""
    _seed()

    trips = _search(client, min_trip_days=5)

    assert trips, "the 10-day trip must still be found"
    assert all(_trip_days(t) >= 5 for t in trips), (
        f"min_trip_days=5 was not applied: {[_trip_days(t) for t in trips]}"
    )


def test_min_trip_days_keeps_trips_at_or_above_the_floor(client):
    """min_trip_days=1 (the default) keeps both trips."""
    _seed()

    trips = _search(client, min_trip_days=1)

    assert len(trips) == 2, [_trip_days(t) for t in trips]


def test_min_trip_days_defaults_to_one_when_omitted(client):
    """Omitting the parameter must not silently exclude short trips."""
    _seed()

    trips = _search(client)

    assert len(trips) == 2, [_trip_days(t) for t in trips]


def test_min_trip_days_above_every_trip_yields_nothing(client):
    """A floor higher than any candidate empties the result set."""
    _seed()

    trips = _search(client, min_trip_days=30)

    assert trips == []


def test_min_trip_days_ignores_non_numeric_input(client):
    """A non-numeric value falls back to the default of 1, it is not a 500."""
    _seed()

    trips = _search(client, min_trip_days="abc")

    assert len(trips) == 2, [_trip_days(t) for t in trips]
