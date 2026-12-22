"""Every DB connection a request opens must be closed again (C5).

``skybreak.db.connection()`` is a context manager that closes in a ``finally``,
but most of ``app.py`` still does ``conn = connect_db()`` ... ``conn.close()``
by hand. That pattern leaks whenever the code between the two raises — and
``list_favorites`` never closed at all.

These tests count open connections around each route by wrapping
``sqlite3.connect`` and tracking ``close()`` calls, so a leak is a hard failure
rather than a slow exhaustion in production.
"""
import sqlite3

import pytest

from skybreak import db
from skybreak.app import app


class _TrackedConnection:
    """Proxy that counts close() calls on a real sqlite3 connection.

    ``sqlite3.Connection.close`` is a read-only slot, so it cannot be patched on
    the instance — hence the wrapper.
    """

    def __init__(self, real, tracker):
        self._real = real
        self._tracker = tracker
        self.close_count = 0

    def close(self):
        self.close_count += 1
        return self._real.close()

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)


class _TrackedConnections:
    """Records every connection opened, and whether it was closed."""

    def __init__(self):
        self.opened = []

    def factory(self):
        real_connect = sqlite3.connect

        def tracked(*args, **kwargs):
            conn = _TrackedConnection(real_connect(*args, **kwargs), self)
            self.opened.append(conn)
            return conn

        return real_connect, tracked

    @property
    def closed(self):
        return sum(1 for c in self.opened if c.close_count)

    @property
    def leaked(self):
        """Connections opened but never closed.

        Counted per connection rather than as a total, because ``close()`` may
        be called twice (e.g. an explicit close plus a ``finally``), which would
        otherwise make the difference negative and hide a real leak.
        """
        return sum(1 for c in self.opened if not c.close_count)


@pytest.fixture()
def tracker(monkeypatch):
    t = _TrackedConnections()
    real_connect, tracked = t.factory()
    monkeypatch.setattr(sqlite3, "connect", tracked)
    # db.connect_db calls sqlite3.connect through the module namespace.
    monkeypatch.setattr(db.sqlite3, "connect", tracked)
    yield t
    # Restore so later tests are unaffected; close anything still open.
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    monkeypatch.setattr(db.sqlite3, "connect", real_connect)


@pytest.fixture()
def client(clean_db):
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


# (method, path, query) for every route that touches the DB directly.
READ_ROUTES = [
    ("GET", "/api/airports", None),
    ("GET", "/api/flights", None),
    ("GET", "/api/flights?airport=FRA", None),
    ("GET", "/api/flights/future", None),
    ("GET", "/api/prices/history?trip_id=1", None),
    ("GET", "/api/settings", None),
    ("GET", "/api/favorites", None),
    ("GET", "/api/turnarounds", None),
    ("GET", "/api/health", None),
    ("GET", "/api/backup/export", None),
]

WRITE_ROUTES = [
    ("POST", "/api/favorites", {"destination_airport": "BCN", "outbound_flight_number": "LH1",
                                "return_flight_number": "LH2", "start_airport": "FRA",
                                "trip_date": "2026-12-04", "return_trip_date": "2026-12-07"}),
    ("PUT", "/api/favorites/1", {"target_price": 100}),
    ("DELETE", "/api/favorites/1", None),
    ("PUT", "/api/destination-targets/BCN", {"target_price": 250}),
    ("POST", "/api/settings", {"refresh_interval_days": "7"}),
]

# DELETE /api/destination-targets/<airport> is covered separately: it only opens
# a connection on the null-target branch, which a parametrised body cannot reach.


def _call(client, method, path, body):
    if method == "GET":
        return client.get(path)
    if method == "POST":
        return client.post(path, json=body or {})
    if method == "PUT":
        return client.put(path, json=body or {})
    return client.delete(path)


@pytest.mark.parametrize("method,path,_body", READ_ROUTES)
def test_read_routes_close_their_connection(client, tracker, method, path, _body):
    """A successful GET must not leave a connection open."""
    _call(client, method, path, None)

    assert tracker.opened, f"{path} opened no connection at all — test is vacuous"
    assert tracker.leaked == 0, (
        f"{path} leaked {tracker.leaked} of {len(tracker.opened)} connection(s)"
    )


@pytest.mark.parametrize("method,path,body", WRITE_ROUTES)
def test_write_routes_close_their_connection(client, tracker, method, path, body):
    """A successful mutation must not leave a connection open."""
    _call(client, method, path, body)

    assert tracker.opened, f"{path} opened no connection at all — test is vacuous"
    assert tracker.leaked == 0, (
        f"{path} leaked {tracker.leaked} of {len(tracker.opened)} connection(s)"
    )


def test_connection_context_manager_closes_on_exception(clean_db, tracker):
    """The helper itself must close even when the body raises."""
    with pytest.raises(RuntimeError):
        with db.connection() as conn:
            conn.execute("SELECT 1")
            raise RuntimeError("boom")

    assert tracker.opened, "no connection opened — test is vacuous"
    assert tracker.leaked == 0


def test_delete_destination_target_with_null_price_closes_connection(client, tracker):
    """The null-target branch opens its own connection; it must be released."""
    resp = client.put("/api/destination-targets/BCN", json={"target_price": None})

    assert resp.status_code == 200
    assert tracker.opened, "no connection opened — test is vacuous"
    assert tracker.leaked == 0, f"leaked {tracker.leaked} connection(s)"


def test_route_closes_connection_when_the_body_raises(client, tracker, monkeypatch):
    """A 500 mid-handler must still release the connection.

    This is the case the hand-rolled ``conn.close()`` pattern gets wrong: the
    close sits after the work, so an exception skips it.
    """
    from skybreak import app as app_module

    def _boom(*args, **kwargs):
        raise RuntimeError("handler exploded")

    # jsonify is called at the end of the handler, after the query ran.
    monkeypatch.setattr(app_module, "jsonify", _boom)

    with pytest.raises(RuntimeError):
        client.get("/api/airports")

    assert tracker.opened, "no connection opened — test is vacuous"
    assert tracker.leaked == 0, f"leaked {tracker.leaked} connection(s) on the error path"
