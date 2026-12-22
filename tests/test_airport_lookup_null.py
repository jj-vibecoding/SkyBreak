"""Regression tests: a NULL airport code must not crash the API.

`fetch_airport_name()` called `iata_code.upper()` with no guard. The flights
columns it is fed from (`destination_icao`, `airport_icao`) are nullable, so a
single row with a NULL destination made `GET /api/flights` return a 500:

    AttributeError: 'NoneType' object has no attribute 'upper'

A missing code is a normal data condition, not an error: the lookup should
return an empty string and let the caller fall back to the raw value.
"""
import sqlite3
import sys

sys.path.insert(0, ".")
from skybreak.airport_lookup import fetch_airport_name, fetch_city_country
from skybreak.app import app
from skybreak.db import db_path


def test_none_code_returns_empty_string():
    """None must not raise; it is a missing code, not a failure."""
    assert fetch_airport_name(None) == ""


def test_empty_and_whitespace_codes_return_empty_string():
    """Empty and whitespace-only codes are equally missing."""
    assert fetch_airport_name("") == ""
    assert fetch_airport_name("   ") == ""


def test_non_string_code_does_not_raise():
    """A non-string code (e.g. an int from bad JSON) must not raise either."""
    assert fetch_airport_name(1234) == ""


def test_city_country_with_none_code_returns_empty():
    """fetch_city_country delegates to the name lookup and must stay safe."""
    assert fetch_city_country(None) == ""


def test_city_country_with_empty_code_returns_empty():
    assert fetch_city_country("") == ""


def test_flights_endpoint_survives_null_destination(clean_db):
    """The endpoint must return 200 when a flight row has a NULL destination."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("DELETE FROM flights")
    conn.execute(
        "INSERT INTO flights "
        "(airport_icao, flight_direction, departure_time, arrival_time, "
        " flight_number, from_icao, to_icao, destination_icao) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("FRA", "departure", "2026-12-24 08:00:00", "2026-12-24 09:00:00",
         "LH1", "FRA", "XYZ", None),
    )
    conn.commit()
    conn.close()

    with app.test_client() as client:
        r = client.get("/api/flights", query_string={
            "airport": "FRA", "date": "2026-12-24",
        })

    assert r.status_code == 200, r.get_data(as_text=True)


def test_flights_endpoint_survives_null_airport(clean_db):
    """Same for a NULL airport_icao on the row itself."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("DELETE FROM flights")
    conn.execute(
        "INSERT INTO flights "
        "(airport_icao, flight_direction, departure_time, arrival_time, "
        " flight_number, from_icao, to_icao, destination_icao) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (None, "departure", "2026-12-24 08:00:00", "2026-12-24 09:00:00",
         "LH1", "FRA", "XYZ", "BER"),
    )
    conn.commit()
    conn.close()

    with app.test_client() as client:
        r = client.get("/api/flights", query_string={
            "airport": "FRA", "date": "2026-12-24",
        })

    assert r.status_code == 200, r.get_data(as_text=True)


def test_known_code_still_resolves():
    """The guard must not break the normal path.

    A bogus code hits the network path and caches an empty result; the point is
    that the function returns a string rather than raising.
    """
    assert isinstance(fetch_airport_name("ZZZ"), str)
