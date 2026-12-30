"""Price fetch must survive Google's interstitial pages.

Live failure (2026-12-30, container log):

    WARNING skybreak.trip_quotes: Outbound quote failed for BSL->AMS 2027-01-16:
    Keine Flugdaten in der Antwort (script ds:1 fehlt)

Google answered the flights request with an interstitial instead of the results
page (``/sgsync`` "Verifying..." page, or a ``consent.google.com`` redirect).
Both responses are HTTP 200 and contain no ``<script class="ds:1">``, so the
old code treated them as "no flight data" and the Trip search showed no price.

The fetcher has to recognise those pages and recover: follow the interstitial
and retry, and when the session lost its consent cookie, rebuild it from the
cookie Google hands out during the consent flow.
"""
import sys

import pytest

sys.path.insert(0, '.')

from skybreak import get_flight_price as gfp

CONSENT_HTML = (
    "<html><head><title>Bevor du zu Google weitergehst</title></head>"
    "<body><p>consent flow</p></body></html>"
)
VERIFYING_HTML = (
    "<html><head><title>Verifying...</title></head><body>sgsync</body></html>"
)
RESULTS_HTML = (
    '<html><head><title>Flüge</title></head><body>'
    '<script class="ds:1">AF_initDataCallback({key: \'ds:1\', data: '
    '[null, null, null, null, null, null, null, [null, [["", ""], ["", ""]]], '
    'null, null, null, null], sideChannel: {}});</script></body></html>'
)


class FakeResponse:
    def __init__(self, text, url="https://www.google.com/travel/flights?tfs=x",
                 status_code=200):
        self.text = text
        self.url = url
        self.status_code = status_code


class FakeClient:
    """Records requests and replays queued responses.

    ``cookie`` is the SOCS value the client currently holds; ``set_cookies``
    updates it so a test can assert the fetcher refreshed it. A consent
    response leaves a SOCS cookie behind, exactly like the real client.
    """

    def __init__(self, responses, cookie=None):
        self.responses = list(responses)
        self.cookie = cookie
        self.requests = []
        self.set_cookie_calls = []

    def get(self, url, params=None):
        self.requests.append((url, params))
        if not self.responses:
            raise AssertionError("FakeClient ran out of queued responses")
        res = self.responses.pop(0)
        if "consent.google.com" in str(res.url):
            self.cookie = self.cookie or "CAAaBgiAk9HZBg"
        return res

    def get_cookies(self, url):
        return {"SOCS": self.cookie} if self.cookie else {}

    def set_cookies(self, url, cookies):
        self.set_cookie_calls.append((url, cookies))
        self.cookie = cookies.get("SOCS", self.cookie)


@pytest.fixture
def db_with_cookie(tmp_path, monkeypatch):
    """Point DB_FILE at a temp DB holding the seeded consent cookie."""
    import sqlite3

    db_file = tmp_path / "skybreak.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('google_consent_cookie', ?)",
        ("CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmRlIAEaBgiAo_CmBg",),
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("DB_FILE", str(db_file))
    return str(db_file)


def test_load_payload_reports_interstitial_kind():
    """The error message must say *which* page Google sent, not 'no data'."""
    with pytest.raises(RuntimeError) as excinfo:
        gfp._load_payload(VERIFYING_HTML)
    assert "Verifying" in str(excinfo.value) or "sgsync" in str(excinfo.value)

    with pytest.raises(RuntimeError) as excinfo:
        gfp._load_payload("<html><body>empty</body></html>")
    assert "ds:1" in str(excinfo.value)


def test_search_recovers_from_verifying_page(db_with_cookie, monkeypatch):
    """sgsync interstitial -> follow it, retry, get the results page."""
    client = FakeClient([
        FakeResponse(VERIFYING_HTML,
                     url="https://www.google.com/sgsync?url=https%3A%2F%2Fwww.google.com"),
        FakeResponse(RESULTS_HTML),
    ], cookie="CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmRlIAEaBgiAo_CmBg")
    monkeypatch.setattr(gfp, "_get_client", lambda: client)

    payload = gfp._search("BSL", "AMS", "2027-01-16")

    assert payload is not None
    assert len(client.requests) == 2  # interstitial, then the retry that works


def test_search_recovers_from_consent_page(db_with_cookie, monkeypatch):
    """Consent redirect -> adopt the SOCS cookie Google sets, then retry."""
    client = FakeClient([
        FakeResponse(CONSENT_HTML, url="https://consent.google.com/c/o?continue=x"),
        FakeResponse(RESULTS_HTML),
    ], cookie=None)
    monkeypatch.setattr(gfp, "_get_client", lambda: client)

    payload = gfp._search("BSL", "AMS", "2027-01-16")

    assert payload is not None
    # The consent flow leaves a SOCS cookie behind; it must be pushed back into
    # the session so the retry is not bounced to consent again.
    assert client.set_cookie_calls, "consent cookie was not refreshed"
    assert client.set_cookie_calls[0][1].get("SOCS")


def test_search_raises_when_google_never_serves_results(db_with_cookie, monkeypatch):
    """Persistent interstitials must surface as an error, not as 'no flights'."""
    verifying = [
        FakeResponse(VERIFYING_HTML, url="https://www.google.com/sgsync?url=x")
        for _ in range(gfp.MAX_INTERSTITIAL_RETRIES + 1)
    ]
    client = FakeClient(verifying,
                        cookie="CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmRlIAEaBgiAo_CmBg")
    monkeypatch.setattr(gfp, "_get_client", lambda: client)

    with pytest.raises(RuntimeError):
        gfp._search("BSL", "AMS", "2027-01-16")


def test_get_client_reads_cookie_from_db(db_with_cookie, monkeypatch):
    """A fresh client must carry the stored consent cookie."""
    monkeypatch.setattr(gfp, "_client", None)
    client = FakeClient([], cookie=None)
    monkeypatch.setattr(gfp, "_new_client", lambda: client)

    built = gfp._get_client()

    assert built is client
    assert client.set_cookie_calls, "stored consent cookie was not applied"
