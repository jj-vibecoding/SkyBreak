"""Importing scraped JSON must not duplicate flights.

``_clear_month`` deletes the airport's rows for a month *before* the child runs,
so a retry or a second scrape of the same airport+month would otherwise insert
the same flights again. ``flights`` has no unique constraint, so nothing stops
the duplicates — they only show up later as doubled results.

The key has to match what the rest of the app queries on: ``/api/turnarounds``
matches on ``(flight_number, departure_time)`` plus the airports, so those are
exactly the columns that must stay unique.
"""
import sqlite3

import pytest

from skybreak import scraper_job
from skybreak.db import db_path

FLIGHT = {
    "date": "2027-01-05",
    "flight_number": "LH400",
    "from": "FRA",
    "to": "SIN",
    "departure": "12:15",
    "arrival": "06:50",
    "arrival_date": "2027-01-06",
    "duration_min": 755,
}


@pytest.fixture()
def db(clean_db):
    """A migrated DB with the one airport the tests scrape."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("INSERT INTO airports (code, name) VALUES (?, ?)", ("FRA", "Frankfurt"))
    conn.commit()
    conn.close()
    yield db_path()


def _rows(path, airport="FRA"):
    conn = sqlite3.connect(path, timeout=30.0)
    rows = conn.execute(
        "SELECT flight_number, departure_time, from_icao, to_icao, flight_date "
        "FROM flights WHERE airport_icao = ?",
        (airport,),
    ).fetchall()
    conn.close()
    return rows


def _flight_count(path, airport="FRA"):
    conn = sqlite3.connect(path, timeout=30.0)
    count = conn.execute(
        "SELECT COUNT(*) FROM flights WHERE airport_icao = ?", (airport,)
    ).fetchone()[0]
    conn.close()
    return count


@pytest.fixture()
def no_network(monkeypatch):
    """Airport names come from a remote CSV; the tests must not need it."""
    monkeypatch.setattr(scraper_job, "fetch_airport_name", lambda code: "Frankfurt")
    monkeypatch.setattr(
        "skybreak.airport_lookup.fetch_airport_name", lambda code: "Singapore"
    )


def test_a_flight_is_written_to_the_database(db, no_network):
    """The basic contract: what the scraper produced ends up in ``flights``."""
    scraper_job._save_kayak("FRA", [FLIGHT], "2027-01")

    rows = _rows(db)
    assert len(rows) == 1, rows
    assert rows[0][0] == "LH400"


def test_importing_the_same_month_twice_does_not_duplicate(db, no_network):
    """Two scrapes of one airport+month must leave one row per flight.

    The caller clears the month *before* the child runs, so a second import of
    the same month lands on top of the first one. ``flights`` has no unique
    constraint, so without a guard the rows simply double.
    """
    scraper_job._save_kayak("FRA", [FLIGHT], "2027-01")
    assert _flight_count(db) == 1

    scraper_job._clear_month("FRA", "2027-01")
    scraper_job._save_kayak("FRA", [FLIGHT], "2027-01")

    assert _flight_count(db) == 1, "the same flight was inserted twice"


def test_a_repeated_flight_inside_one_batch_is_stored_once(db, no_network):
    """The child can emit the same flight twice; the DB must not notice."""
    scraper_job._save_kayak("FRA", [FLIGHT, dict(FLIGHT)], "2027-01")

    assert len(_rows(db)) == 1


def test_a_different_departure_of_the_same_flight_number_is_kept(db, no_network):
    """Uniqueness is per flight instance, not per flight number."""
    other = dict(FLIGHT, departure="21:40")
    scraper_job._save_kayak("FRA", [FLIGHT, other], "2027-01")

    assert len(_rows(db)) == 2


def test_a_flight_to_a_different_destination_is_kept(db, no_network):
    other = dict(FLIGHT, to="JNB")
    scraper_job._save_kayak("FRA", [FLIGHT, other], "2027-01")

    assert len(_rows(db)) == 2


def test_an_arrival_is_stored_once_too(db, no_network):
    """Arrivals share the code path and must be deduplicated as well."""
    arrival = dict(FLIGHT, **{"from": "SIN", "to": "FRA"})
    scraper_job._save_kayak("FRA", [arrival, dict(arrival)], "2027-01")

    rows = _rows(db)
    assert len(rows) == 1, rows
    assert rows[0][2] == "SIN" and rows[0][3] == "FRA"
