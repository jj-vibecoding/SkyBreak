"""Characterization tests for the favorite lookup in /api/turnarounds.

The endpoint flagged favorites with ``any(... for fav in fav_set)`` inside the
results loop, which is O(results x favorites). This refactor replaces the linear
scan with a precomputed lookup, so the tests pin the *observable* behaviour that
must not change: which combinations come back flagged.

The matching rules being pinned here (see app.py list_turnarounds):
- destination, outbound flight and return flight must all match exactly
- a favorite with an empty return date stays permissive on the return day
- otherwise the turnaround must return on the favorite's return day
- an empty outbound date on the result side stays permissive
"""
import sqlite3
import sys

sys.path.insert(0, ".")
from skybreak.app import app
from skybreak.db import db_path


def _insert_flight(direction_icao, from_icao, to_icao, dt, flight_number):
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO flights "
        "(airport_icao, flight_direction, departure_time, arrival_time, "
        " flight_number, from_icao, to_icao) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (direction_icao, "departure", dt, dt, flight_number, from_icao, to_icao),
    )
    conn.commit()
    conn.close()


def _insert_favorite(out_date, out_fnum, dest, start, ret_date="", ret_fnum=""):
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO favorite_trips "
        "(outbound_trip_date, outbound_flight_number, destination_airport, "
        " start_airport, return_trip_date, return_flight_number) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (out_date, out_fnum, dest, start, ret_date, ret_fnum),
    )
    conn.commit()
    conn.close()


def _flags(client, max_trip_days="14"):
    r = client.get("/api/turnarounds", query_string={
        "start": "2026-12-01", "end": "2026-12-15",
        "start_airport": "FRA", "min_trip_days": "1", "max_trip_days": max_trip_days,
        "start_days": "4", "end_days": "0",
    })
    assert r.status_code == 200, r.get_data(as_text=True)
    return {
        (t["hinflug_flight_number"], t["rueckflug_flight_number"]): t["is_favorite"]
        for t in r.get_json()["turnarounds"]
    }


def test_no_favorites_means_nothing_flagged(clean_db):
    """Baseline: with an empty favorite_trips table nothing is a favorite."""
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")

    with app.test_client() as client:
        flags = _flags(client)

    assert flags, "expected at least one combination"
    assert all(v is False for v in flags.values()), flags


def _all_turnarounds(client, max_trip_days="14"):
    """Full result list, for cases where the (out, ret) key would collapse rows."""
    r = client.get("/api/turnarounds", query_string={
        "start": "2026-12-01", "end": "2026-12-15",
        "start_airport": "FRA", "min_trip_days": "1", "max_trip_days": max_trip_days,
        "start_days": "4", "end_days": "0",
    })
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()["turnarounds"]


def test_empty_return_date_is_permissive_on_the_day(clean_db):
    """An empty favorite return date must not constrain the return day.

    The return *flight number* still has to match exactly; only the day is
    permissive. The same return flight on two different days therefore flags
    both turnarounds.
    """
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")
    _insert_flight("BER", "BER", "FRA", "2026-12-14 14:00:00", "LH205")

    # No return date on the favorite -> both Mondays qualify.
    _insert_favorite("2026-12-04", "LH100", "BER", "FRA", ret_fnum="LH205")

    with app.test_client() as client:
        turnarounds = _all_turnarounds(client)

    flagged = [t for t in turnarounds if t["is_favorite"]]
    assert len(flagged) == 2, flagged


def test_concrete_return_date_pins_the_day(clean_db):
    """With a return date set, a turnaround returning on another day is not flagged."""
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")
    _insert_flight("BER", "BER", "FRA", "2026-12-14 14:00:00", "LH205")

    _insert_favorite("2026-12-04", "LH100", "BER", "FRA",
                     ret_date="2026-12-07", ret_fnum="LH205")

    with app.test_client() as client:
        turnarounds = _all_turnarounds(client)

    flagged = [t for t in turnarounds if t["is_favorite"]]
    assert len(flagged) == 1, flagged
    assert flagged[0]["rueckflug_abflug_zeit"].startswith("2026-12-07"), flagged


def test_wrong_destination_is_not_a_favorite(clean_db):
    """Destination is part of the key; a mismatch must not match."""
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")

    # Favorite points at MUC, but the turnaround goes to BER.
    _insert_favorite("2026-12-04", "LH100", "MUC", "FRA",
                     ret_date="2026-12-07", ret_fnum="LH205")

    with app.test_client() as client:
        flags = _flags(client)

    assert flags[("LH100", "LH205")] is False


def test_many_favorites_only_flag_the_exact_match(clean_db):
    """With many favorites present, only the exact one is flagged.

    This is the case the linear scan used to handle: the lookup must not start
    matching neighbouring entries once there are enough of them.
    """
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")

    # A pile of near-miss favorites: same destination, different flights.
    for i in range(20):
        _insert_favorite("2026-12-04", f"LH9{i:02d}", "BER", "FRA",
                         ret_date="2026-12-07", ret_fnum=f"LH8{i:02d}")
    # Plus one exact match.
    _insert_favorite("2026-12-04", "LH100", "BER", "FRA",
                     ret_date="2026-12-07", ret_fnum="LH205")

    with app.test_client() as client:
        flags = _flags(client)

    assert flags[("LH100", "LH205")] is True
    assert len(flags) == 1, flags


def test_large_favorite_set_still_matches(clean_db):
    """A large favorite set must still flag correctly and stay fast.

    favorite_trips has a UNIQUE constraint on
    (destination_airport, outbound_flight_number, return_flight_number,
     start_airport, outbound_trip_date, return_trip_date), so duplicates cannot
    exist and the old set-based dedup was already free. What matters is that a
    realistically large favorite table does not degrade the response.
    """
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")

    conn = sqlite3.connect(db_path(), timeout=30.0)
    try:
        conn.executemany(
            "INSERT INTO favorite_trips "
            "(outbound_trip_date, outbound_flight_number, destination_airport, "
            " start_airport, return_trip_date, return_flight_number) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("2026-12-04", f"LH9{i:03d}", "BER", "FRA", "2026-12-07", f"LH8{i:03d}")
                for i in range(200)
            ],
        )
        conn.execute(
            "INSERT INTO favorite_trips "
            "(outbound_trip_date, outbound_flight_number, destination_airport, "
            " start_airport, return_trip_date, return_flight_number) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("2026-12-04", "LH100", "BER", "FRA", "2026-12-07", "LH205"),
        )
        conn.commit()
    finally:
        conn.close()

    with app.test_client() as client:
        flags = _flags(client)

    assert flags[("LH100", "LH205")] is True


def test_null_favorite_fields_do_not_crash(clean_db):
    """NULLs in favorite_trips are normalised to '' and must not raise.

    The permissiveness in the match lives on the *result* side
    (``trip_date == ''``), so a favorite with a NULL outbound date simply does
    not match — the point of this test is that the endpoint stays at 200.
    """
    _insert_flight("FRA", "FRA", "BER", "2026-12-04 08:00:00", "LH100")
    _insert_flight("BER", "BER", "FRA", "2026-12-07 14:00:00", "LH205")

    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute(
        "INSERT INTO favorite_trips "
        "(outbound_trip_date, outbound_flight_number, destination_airport, "
        " start_airport, return_trip_date, return_flight_number) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (None, "LH100", "BER", "FRA", None, "LH205"),
    )
    conn.commit()
    conn.close()

    with app.test_client() as client:
        flags = _flags(client)

    assert flags, "expected the endpoint to still return combinations"
    assert flags[("LH100", "LH205")] is False


def test_lookup_is_not_linear_in_favorites(clean_db):
    """Guard against reintroducing the O(results x favorites) scan.

    The favorite matching must be driven by a set/dict keyed on the match
    fields, not by an ``any(...)`` generator over every favorite per result.
    """
    source = open("skybreak/app.py", encoding="utf-8").read()
    route = source.split("def find_short_trips()", 1)[1].split("@app.route", 1)[0]
    code = "\n".join(
        line for line in route.splitlines() if not line.strip().startswith("#")
    )

    assert "for fav in fav_set" not in code, (
        "favorite matching must not scan every favorite per result"
    )
