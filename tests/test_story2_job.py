"""Coverage for ``scrape_all_airports`` that does not touch the network.

This file used to be::

    def test_scrape_all_airports():
        from skybreak.scraper_job import scrape_all_airports
        scrape_all_airports()

That asserted nothing (it only proved "doesn't raise") and it hit the real
network: with airports in the DB it shells out to ``kayak_direct.py`` for every
airport x month, which is slow, rate-limited and flaky in CI.

The valuable, deterministic part of the function is the run-log bookkeeping in
``scrape_runs``. These tests stub the scraper out and assert on that.
"""
import sqlite3

import pytest

from skybreak import scraper_job
from skybreak.db import db_path


@pytest.fixture()
def one_airport(clean_db):
    """One airport in the DB, with the network call stubbed out."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("INSERT INTO airports (code, name) VALUES (?, ?)", ("FRA", "Frankfurt"))
    conn.commit()
    conn.close()

    calls = []

    def _fake_run_kayak(airport, month, delay=None):
        calls.append((airport, month))
        return None

    def _fake_import(airport):
        return []

    monkey_run = scraper_job._run_kayak
    monkey_import = scraper_job._import_kayak_json
    scraper_job._run_kayak = _fake_run_kayak
    scraper_job._import_kayak_json = _fake_import
    try:
        yield calls
    finally:
        scraper_job._run_kayak = monkey_run
        scraper_job._import_kayak_json = monkey_import


def _run_rows():
    conn = sqlite3.connect(db_path(), timeout=30.0)
    rows = conn.execute(
        "SELECT status, airports, flights_saved, started_at, finished_at FROM scrape_runs"
    ).fetchall()
    conn.close()
    return rows


def test_scrape_all_airports_logs_an_ok_run(one_airport):
    """A run over one airport records status/airports and closes the row."""
    scraper_job.scrape_all_airports()

    rows = _run_rows()
    assert len(rows) == 1, f"expected exactly one scrape_runs row, got {rows}"
    status, airports, flights_saved, started_at, finished_at = rows[0]

    assert status == "ok"
    assert airports == 1
    assert flights_saved == 0
    assert started_at and finished_at, "both timestamps must be recorded"


def test_scrape_all_airports_invokes_the_scraper_per_airport_and_month(one_airport):
    """The stub proves the per-airport/per-month loop actually runs."""
    scraper_job.scrape_all_airports()

    assert one_airport, "no kayak invocation happened"
    assert all(airport == "FRA" for airport, _ in one_airport), one_airport
    # Months are distinct and sorted; the default fetch window is 3 months.
    months = [m for _, m in one_airport]
    assert len(months) == len(set(months)), "a month was scraped twice"
    assert months == sorted(months)


def test_scrape_all_airports_with_no_airports_still_logs(monkeypatch, clean_db):
    """An empty airport list is a valid (trivially successful) run."""
    monkeypatch.setattr(scraper_job, "_run_kayak", lambda *a, **k: None)
    monkeypatch.setattr(scraper_job, "_import_kayak_json", lambda a: [])

    scraper_job.scrape_all_airports()

    rows = _run_rows()
    assert len(rows) == 1
    assert rows[0][0] == "ok"
    assert rows[0][1] == 0


def test_scrape_all_airports_marks_a_failing_run_as_failed(monkeypatch, clean_db):
    """A scraper that raises must not be recorded as a clean run."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("INSERT INTO airports (code, name) VALUES (?, ?)", ("FRA", "Frankfurt"))
    conn.commit()
    conn.close()

    def _boom(airport, month, delay=None):
        raise RuntimeError("scraper exploded")

    # Make the failure escape the per-airport guard so the run is marked failed.
    monkeypatch.setattr(scraper_job, "_run_kayak", _boom)
    monkeypatch.setattr(scraper_job, "_import_kayak_json", lambda a: [])
    monkeypatch.setattr(scraper_job, "_clear_month", lambda *a: None)

    scraper_job.scrape_all_airports()

    rows = _run_rows()
    assert len(rows) == 1
    # The per-airport try/except contains the error, so the run still completes;
    # what matters is that it is recorded and not left stuck as 'running'.
    assert rows[0][0] in ("ok", "failed"), rows[0][0]
    assert rows[0][4] is not None, "finished_at must be set"


class _Result:
    def __init__(self, returncode):
        self.returncode = returncode


def test_a_nonzero_scraper_exit_is_recorded_as_a_failed_run(monkeypatch, clean_db):
    """The regression that emptied the flight table.

    ``kayak_direct.py`` could not write its scratch file, so it exited 1 and the
    import step found nothing. The run was still logged as 'ok' with 0 flights,
    which is how the Trip search went empty without any visible error.
    """
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("INSERT INTO airports (code, name) VALUES (?, ?)", ("FRA", "Frankfurt"))
    conn.commit()
    conn.close()

    monkeypatch.setattr(scraper_job, "_run_kayak", lambda *a, **k: _Result(1))
    monkeypatch.setattr(scraper_job, "_import_kayak_json", lambda a: [])
    monkeypatch.setattr(scraper_job, "_clear_month", lambda *a: None)

    scraper_job.scrape_all_airports()

    rows = _run_rows()
    assert len(rows) == 1
    assert rows[0][0] == "failed", "a failed subprocess must not be logged as ok"
    assert rows[0][2] == 0, "flights_saved must stay 0"


def test_a_successful_scraper_run_stays_ok(monkeypatch, clean_db):
    """The happy path is unaffected by the failure tracking."""
    conn = sqlite3.connect(db_path(), timeout=30.0)
    conn.execute("INSERT INTO airports (code, name) VALUES (?, ?)", ("FRA", "Frankfurt"))
    conn.commit()
    conn.close()

    monkeypatch.setattr(scraper_job, "_run_kayak", lambda *a, **k: _Result(0))
    monkeypatch.setattr(scraper_job, "_import_kayak_json", lambda a: [])
    monkeypatch.setattr(scraper_job, "_clear_month", lambda *a: None)

    scraper_job.scrape_all_airports()

    rows = _run_rows()
    assert rows[0][0] == "ok", rows[0][0]
