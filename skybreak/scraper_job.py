import json
import logging
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

from skybreak.airport import fetch_airport_name
from skybreak.db import connect_db, get_setting
from skybreak.db_migrate import apply_migrations

logger = logging.getLogger(__name__)

# Directory for the scraper's intermediate <IATA>_direct.json files.
#
# kayak_direct.py defaults its output to "<IATA>_direct.json" relative to the
# current working directory, which is /app in the container. The container runs
# unprivileged (see docker/entrypoint.sh) and /app is owned by the build-time
# user, so that write fails with PermissionError. The subprocess then exits
# non-zero, no JSON is found, and the refresh scrape saves 0 flights for every
# airport -- which empties the Trip search, because /api/turnarounds only looks
# at future departures. Keep the scratch files in a directory the app can write.
SCRATCH_DIR_ENV = "SKYBREAK_TMP_DIR"


def _is_writable(path: str) -> bool:
    """True only if a file can really be created in ``path``.

    ``os.access`` is not enough: it reports the *effective* user's view and has
    been observed returning True for a directory the process cannot write to.
    An actual write is the only reliable probe.
    """
    probe = os.path.join(path, ".skybreak-write-probe")
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("x")
    except OSError:
        return False
    try:
        os.remove(probe)
    except OSError:
        pass
    return True


def _fallback_scratch_dir() -> str:
    """A stable, per-uid directory used when no candidate is writable.

    The path is derived from the uid, not from ``mkdtemp``, so every call in one
    scrape returns the *same* directory. ``_scratch_dir()`` is called several
    times per airport-month (the child's ``-o`` path, the child's ``cwd``, and
    the import step); handing out a fresh ``mkdtemp`` each time made the child
    write to directory A while the import looked in directory B, which is why a
    run could log ``Saved 1398 flights -> ...`` and then ``Saved 0 flights``.
    A stable path also survives restarts, so no temp dir accumulates per run.
    """
    base = os.path.join(tempfile.gettempdir(), f"skybreak-scratch-{os.getuid()}")
    try:
        os.makedirs(base, mode=0o700, exist_ok=True)
    except OSError:
        # Another uid may own a stale directory at that path; fall back to a
        # unique one rather than failing the whole scrape.
        return tempfile.mkdtemp(prefix="skybreak-scratch-")
    return base


def _scratch_dir() -> str:
    """Writable directory for the scraper's intermediate JSON files.

    The configured directory is used when it is writable. When it is not — the
    image pre-creates ``/tmp/skybreak-scratch`` for the build-time user, but the
    container may run as a different PUID — fall back to a per-user temp
    directory instead of handing back a path the child cannot write to.

    A directory the process did not create is never re-permissioned: it may be
    shared with another uid (the container runs as PUID/PGID, the image's
    build-time user is a different id), and tightening it would break exactly
    the write this helper is supposed to make possible.
    """
    candidates = []
    configured = os.environ.get(SCRATCH_DIR_ENV)
    if configured:
        candidates.append(configured)
    candidates.append(os.path.join(tempfile.gettempdir(), "skybreak-scratch"))

    for path in candidates:
        existed = os.path.isdir(path)
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            continue
        if not existed:
            # Scraped schedules are not secret, but they are user data; a
            # directory we just created is owner-only.
            try:
                os.chmod(path, 0o700)
            except OSError:
                pass
        if _is_writable(path):
            return path

    # Nothing pre-created works; use a stable per-uid directory so the write and
    # the read-back land in the same place.
    path = _fallback_scratch_dir()
    logger.warning("no writable scratch dir among %s; using %s", candidates, path)
    return path


def _kayak_output_path(airport) -> str:
    """Absolute path kayak_direct.py should write its results to."""
    return os.path.join(_scratch_dir(), f"{str(airport).strip().upper()}_direct.json")


# The package root, i.e. the directory that contains ``skybreak/``. Everything the
# child needs is addressed from here, so the invocation does not depend on the
# CWD: the child runs in the scratch directory, which is not the repo.
_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_KAYAK_SCRIPT = os.path.join(_PACKAGE_ROOT, "skybreak", "kayak_direct.py")


def _run_kayak(airport, month, delay=None):
    # Baumhöhe: DB-Delayed-Wert (ms) lesen, falls nicht gesetzt Fallback 0.5
    if delay is None:
        try:
            conn = connect_db()
            row = conn.execute("SELECT value FROM settings WHERE key = ?", ("scrape_delay_ms",)).fetchone()
            conn.close()
            delay = float(row[0]) / 1000.0 if row and row[0] else 0.5
        except Exception:
            delay = 0.5
    cmd = [sys.executable, _KAYAK_SCRIPT, airport, "-m", month, "-d", "both", "--delay", str(delay)]
    # Write the scratch JSON into a directory the app can actually write to,
    # instead of letting kayak_direct.py default to the (read-only) CWD.
    out_path = _kayak_output_path(airport)
    cmd += ["-o", out_path]
    # The child runs in the scratch dir, so "." would not resolve to the package
    # root any more; hand it the absolute root instead.
    env = os.environ.copy(); env["PYTHONPATH"] = _PACKAGE_ROOT
    try:
        res = subprocess.run(
            cmd, stdout=None, stderr=None, timeout=300, env=env, cwd=_scratch_dir()
        )
        logger.info("kayak %s %s finished (returncode %s)", airport, month, res.returncode)
        return res
    except Exception as e:
        logger.warning("subprocess %s %s: %s", airport, month, e)
        return None

def _import_kayak_json(airport):
    path = _kayak_output_path(airport)
    if not os.path.exists(path): return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("flights", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    except Exception as e:
        logger.warning("read json %s: %s", path, e)
        return []
    finally:
        # Never leave a stale file behind: a leftover would be re-imported by the
        # next airport/month that fails to produce its own.
        try:
            os.remove(path)
        except OSError:
            pass

def _clear_month(airport, month):
    conn = connect_db()
    conn.execute("DELETE FROM flights WHERE airport_icao = ? AND (month_key = ? OR flight_date LIKE ?)",
                 (airport.upper(), month, month + "-%"))
    conn.commit()
    conn.close()

def _save_kayak(airport, flights, month):
    conn = connect_db()
    airport_name = fetch_airport_name(airport.upper()) or airport.upper()
    # ``flights`` has no unique constraint, and the caller deletes the month's
    # rows only *before* the child runs. A retry, a second scrape of the same
    # airport+month or a flight the child emitted twice would therefore insert
    # the same row again, and the duplicates surface later as doubled Trip
    # results. Deduplicate on the columns the app matches on.
    seen = set()
    for f in flights:
        try:
            date_str = f.get("date") or f.get("flight_date") or ""
            if not date_str: continue
            month_key = str(date_str)[:7] if len(str(date_str)) >= 7 else month
            flight_number = f.get("flight_number") or f.get("flightNumber") or ""
            from_icao = f.get("from") or f.get("from_icao") or airport.upper()
            to_icao = f.get("to") or f.get("to_icao") or ""
            departure_str = f.get("departure") or ""
            arrival_str = f.get("arrival") or ""
            arrival_date = f.get("arrival_date") or f.get("arrivalDate") or date_str
            duration = f.get("duration_min") or f.get("duration_minutes") or f.get("duration")
            try: duration_minutes = int(duration) if duration is not None else None
            except: duration_minutes = None
            direction = "departure" if str(from_icao).upper() == str(airport.upper()).upper() else "arrival"
            dest_icao = to_icao if direction == "departure" else from_icao
            if str(dest_icao or "").upper() == str(airport.upper()).upper(): continue
            key = (date_str, flight_number, str(from_icao).upper(), str(to_icao).upper(), departure_str)
            if key in seen:
                logger.debug("skip duplicate flight %s", key)
                continue
            seen.add(key)
            from skybreak.airport_lookup import fetch_airport_name as lookup_name
            dest_name = lookup_name(dest_icao) or dest_icao
            conn.execute("INSERT INTO flights (airport_icao, airport_name, destination_icao, destination_name, flight_direction, flight_date, flight_number, from_icao, to_icao, departure, arrival, departure_time, arrival_time, arrival_date, duration_minutes, month_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (airport.upper(), airport_name, dest_icao, dest_name, direction, date_str, flight_number, from_icao, to_icao, departure_str, arrival_str,
                          (date_str + " " + departure_str) if date_str and departure_str else None,
                          (date_str + " " + arrival_str) if date_str and arrival_str else None,
                          arrival_date, duration_minutes, month_key))
        except Exception as e:
            logger.warning("save flight %s: %s", f, e)
    conn.commit()
    conn.close()

def scrape_single_airport(airport_code):
    """Scrape flight schedule for a single airport (no run-log row)."""
    apply_migrations()
    max_raw = get_setting("fetch_max_months") or get_setting("fetch_max_days") or "3"
    try:
        max_months = int(max_raw)
    except Exception:
        max_months = 3
    max_months = max(1, min(max_months, 12))
    now = datetime.now()
    months = sorted({(now + timedelta(days=30*i)).strftime("%Y-%m") for i in range(max_months)})

    airport = airport_code.upper()
    total_saved = 0
    try:
        for month in months:
            logger.info("Kayak fetch %s %s (single)", airport, month)
            _clear_month(airport, month)
            res = _run_kayak(airport, month)
            flights = _import_kayak_json(airport)
            _save_kayak(airport, flights, month)
            total_saved += len(flights)
            logger.info("Saved %d flights for %s %s", len(flights), airport, month)
    except Exception as e:
        logger.warning("scrape_single_airport %s error: %s", airport, e)
    return total_saved


def scrape_all_airports():
    """Scrape all airports and log the run in ``scrape_runs``."""
    # Schema is owned by the versioned migration; ensure it before scraping.
    apply_migrations()
    conn = connect_db()

    # ── start run-log row ────────────────────────────────────────────────
    try:
        run_id = conn.execute(
            "INSERT INTO scrape_runs (started_at, status) VALUES (?, 'running')",
            (datetime.now().isoformat(),),
        ).lastrowid
        conn.commit()
    except Exception:
        run_id = None  # tables may not exist yet

    rows = conn.execute("SELECT code FROM airports").fetchall()
    conn.close()
    max_raw = get_setting("fetch_max_months") or get_setting("fetch_max_days") or "3"
    try: max_months = int(max_raw)
    except: max_months = 3
    max_months = max(1, min(max_months, 12))
    now = datetime.now()
    months = sorted({(now + timedelta(days=30*i)).strftime("%Y-%m") for i in range(max_months)})

    total_airports = len(rows)
    total_flights_saved = 0
    # Per-airport failures are contained below, so track them explicitly: a run
    # where every airport failed used to be recorded as 'ok', which hid the
    # empty-flight-table bug behind a healthy-looking status.
    failed_airports = []
    status = "ok"
    try:
        for (code,) in rows:
            airport = code.upper()
            try:
                for month in months:
                    logger.info("Kayak fetch %s %s", airport, month)
                    _clear_month(airport, month)
                    res = _run_kayak(airport, month)
                    if res is not None and res.returncode != 0:
                        # The child failed (e.g. it could not write its scratch
                        # file); importing would silently yield 0 flights.
                        raise RuntimeError(
                            f"kayak_direct.py exited with {res.returncode}"
                        )
                    flights = _import_kayak_json(airport)
                    _save_kayak(airport, flights, month)
                    total_flights_saved += len(flights)
                    logger.info("Saved %d flights for %s %s", len(flights), airport, month)
            except Exception as e:
                failed_airports.append(airport)
                logger.warning("Kayak fetch failed %s: %s", airport, e)
    except Exception as e:
        status = "failed"
        logger.warning("scrape_all_airports error: %s", e)

    # ── finish run-log row ───────────────────────────────────────────────
    if failed_airports:
        # A run where any airport failed is not a clean run: the flights for those
        # airports are simply gone, which is what emptied the Trip search.
        status = "failed"
    if run_id is not None:
        try:
            conn2 = connect_db()
            conn2.execute(
                "UPDATE scrape_runs SET finished_at = ?, status = ?, airports = ?, flights_saved = ? "
                "WHERE id = ?",
                (datetime.now().isoformat(), status, total_airports, total_flights_saved, run_id),
            )
            conn2.commit()
            conn2.close()
        except Exception:
            pass  # logging must not break the scrape
    if failed_airports:
        logger.warning(
            "scrape_all_airports finished with %d/%d airports failed: %s",
            len(failed_airports), total_airports, ", ".join(sorted(set(failed_airports))),
        )

def start_price_scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler
    try:
        interval = int(get_setting("price_fetch_interval_hours") or "6")
    except Exception as e:
        logger.error("Fehler beim Lesen des Preis-Intervalls: %s", e)
        interval = 6
    if interval <= 0:
        logger.info("Preis-Scheduler deaktiviert (intervall <= 0)")
        return
    try:
        scheduler = BackgroundScheduler()
        scheduler.add_job(scrape_favorite_prices, "interval", hours=interval, id="price_scheduler", coalesce=True, max_instances=1)
        scheduler.start()
        logger.info("Preis-Scheduler gestartet: %d Stunden", interval)
    except Exception as e:
        logger.error("Preis-Scheduler konnte nicht gestartet werden: %s", e)


def start_refresh_scheduler():
    """Start a background scheduler that refreshes all flight schedules.

    Reads ``refresh_interval_days`` from settings (default 7).
    Interval <= 0 disables the scheduler and returns None.
    Returns the BackgroundScheduler instance when started, or None when disabled.
    """
    from apscheduler.schedulers.background import BackgroundScheduler
    try:
        interval = int(get_setting("refresh_interval_days") or "7")
    except Exception as e:
        logger.error("Fehler beim Lesen des Refresh-Intervalls: %s", e)
        interval = 7
    if interval <= 0:
        logger.info("Refresh-Scheduler deaktiviert (intervall <= 0)")
        return None
    try:
        scheduler = BackgroundScheduler()
        scheduler.add_job(
            scrape_all_airports,
            "interval",
            days=interval,
            id="refresh_scheduler",
            coalesce=True,
            max_instances=1,
        )
        scheduler.start()
        logger.info("Refresh-Scheduler gestartet: alle %d Tage", interval)
        return scheduler
    except Exception as e:
        logger.error("Refresh-Scheduler konnte nicht gestartet werden: %s", e)
        return None


def scrape_favorite_prices():
    """Preise aller favorisierten Trips abfragen und in ``price_runs`` loggen."""
    logger.info("Starting automatic price update for all favorites")

    # ── start run-log row ────────────────────────────────────────────────
    try:
        conn_start = connect_db()
        run_id = conn_start.execute(
            "INSERT INTO price_runs (started_at, status) VALUES (?, 'running')",
            (datetime.now().isoformat(),),
        ).lastrowid
        conn_start.commit()
        conn_start.close()
    except Exception:
        run_id = None

    try:
        conn = connect_db()
        rows = conn.execute("SELECT id FROM favorite_trips").fetchall()
        conn.close()
        logger.info("Found %d favorite trips to update", len(rows))
        if not rows:
            logger.info("No favorite trips found, skipping price update")

        from skybreak.flight_prices import fetch_prices_favorite
        success_count = 0
        fail_count = 0
        for (fav_id,) in rows:
            try:
                result = fetch_prices_favorite(fav_id, force=True)
                if "error" in result:
                    logger.warning("Preis-Update Favorit %s fehlgeschlagen: %s", fav_id, result.get("error"))
                    fail_count += 1
                else:
                    logger.debug("Preis-Update Favorit %s erfolgreich: %s", fav_id, result.get("price_total"))
                    success_count += 1
                    # Evaluate alert after successful fetch (must not break the loop)
                    try:
                        from skybreak.notifications import evaluate_alert
                        evaluate_alert(fav_id)
                    except Exception:
                        pass  # alert failure must never break price loop
            except Exception as e:
                logger.warning("Preis-Update Favorit %s fehlgeschlagen: %s", fav_id, e)
                fail_count += 1
        logger.info("Preis-Update abgeschlossen: %d erfolgreich, %d fehlgeschlagen", success_count, fail_count)
        status = "ok" if fail_count == 0 else "failed"
    except Exception as e:
        logger.warning("Preis-Scheduler Fehler: %s", e)
        status = "failed"

    # ── finish run-log row ───────────────────────────────────────────────
    if run_id is not None:
        try:
            conn2 = connect_db()
            conn2.execute(
                "UPDATE price_runs SET finished_at = ?, status = ?, total = ?, success = ?, failed = ? "
                "WHERE id = ?",
                (
                    datetime.now().isoformat(),
                    status,
                    success_count + fail_count,
                    success_count,
                    fail_count,
                    run_id,
                ),
            )
            conn2.commit()
            conn2.close()
        except Exception:
            pass  # logging must not break the price update

def save_flights(airport, flights, month=None):
    # Handle nested API-style flight objects (departure/arrival with scheduledTime/airport)
    parsed = []
    for f in flights if isinstance(flights, list) else [flights]:
        if isinstance(f, dict) and ("departure" in f or "arrival" in f):
            dep = f.get("departure") or {}
            arr = f.get("arrival") or {}
            dep_airport = dep.get("airport") or {}
            arr_airport = arr.get("airport") or {}
            dep_time_raw = dep.get("scheduledTime")
            arr_time_raw = arr.get("scheduledTime")
            if isinstance(dep_time_raw, dict):
                dep_time_raw = dep_time_raw.get("utc", "")
            if isinstance(arr_time_raw, dict):
                arr_time_raw = arr_time_raw.get("utc", "")
            dep_time = str(dep_time_raw) if dep_time_raw else ""
            arr_time = str(arr_time_raw) if arr_time_raw else ""
            parsed.append({
                "from": dep_airport.get("icao") or airport.upper(),
                "to": arr_airport.get("icao") or "",
                "date": dep_time[:10] if dep_time else (arr_time[:10] if arr_time else ""),
                "departure": dep_time[11:16] if len(dep_time) >= 16 else (dep_time if dep_time else ""),
                "arrival": arr_time[11:16] if len(arr_time) >= 16 else (arr_time if arr_time else ""),
                "flight_number": f.get("number") or f.get("flightNumber") or "",
                "duration_minutes": None,
            })
        else:
            parsed.append(f)
    return _save_kayak(airport, parsed, month or "")

def clean_old_flights():
    conn = connect_db(timeout=5)
    conn.execute("DELETE FROM flights WHERE flight_date < date('now') OR (flight_date IS NULL AND departure < datetime('now'))")
    conn.commit(); conn.close()
