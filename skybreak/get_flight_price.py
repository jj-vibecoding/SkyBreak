"""Preis eines Direktflugs per Flugnummer über fast-flights 3.x.

Aufruf:
    from flight_price import get_flight_price
    get_flight_price("ARN", "FRA", "2026-10-04", "LH805")  # -> 183.0 oder None
"""
import json
import logging
import random
import re
import threading
import time
from collections import OrderedDict

from fast_flights import FlightQuery, Passengers, create_query
from primp import Client
from selectolax.lexbor import LexborHTMLParser

from skybreak.db import connect_db

logger = logging.getLogger(__name__)
FLIGHTS_URL = "https://www.google.com/travel/flights"

# Backoff bei 429: 15 s, 45 s, 2:15, 6:45, ~20 min, dann 60 min (je ±20 % Jitter)
BACKOFF_BASE = 15.0
BACKOFF_FACTOR = 3.0
BACKOFF_MAX = 3600.0
MAX_RATE_LIMIT_RETRIES = 8  # pro Aufruf; danach RuntimeError

_client = None
# Globaler Cooldown: gilt für alle Aufrufe, damit die Batch-Schleife nicht weiterhämmert
_rl_lock = threading.Lock()
_blocked_until = 0.0     # time.monotonic()
_consecutive_429 = 0     # wird erst nach erfolgreichem Request zurückgesetzt

# Cache der Suchergebnisse pro (from, to, date): mehrere Flugnummern derselben Suche -> 1 Request
CACHE_MAX_ENTRIES = 500
CACHE_TTL = 3600.0
_cache = OrderedDict()   # key -> (time.monotonic(), Preistabelle); älteste zuerst
_cache_lock = threading.Lock()

def _load_cookie():
    try:
        conn = connect_db(timeout=5.0)
        row = conn.execute("SELECT value FROM settings WHERE key='google_consent_cookie'").fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None

def _new_client():
    return Client(impersonate="chrome_145", impersonate_os="macos", referer=True, cookie_store=True, verify=False)

def _apply_cookie(client, cookie):
    """SOCS-Cookie in die Session legen (None/leer -> nichts tun)."""
    if cookie:
        client.set_cookies("https://www.google.com", {"SOCS": cookie})
        return True
    return False

def _get_client():
    global _client
    if _client is None:
        _client = _new_client()
        if not _apply_cookie(_client, _load_cookie()):
            logger.info("Kein Cookie in DB")
    return _client

def _retry_after_seconds(res):
    """Retry-After-Header in Sekunden (nur Zahlenform), sonst None."""
    try:
        value = res.headers.get("retry-after") or res.headers.get("Retry-After")
        return max(0.0, float(value)) if value else None
    except (AttributeError, TypeError, ValueError):
        return None

def _wait_for_cooldown():
    with _rl_lock:
        remaining = _blocked_until - time.monotonic()
    if remaining > 0:
        logger.info("Rate-Limit-Cooldown aktiv, warte %.0f s", remaining)
        time.sleep(remaining)

def _register_rate_limit(res):
    """Cooldown verlängern (exponentiell über aufeinanderfolgende 429) und Session verwerfen."""
    global _blocked_until, _consecutive_429, _client
    with _rl_lock:
        _consecutive_429 += 1
        delay = min(BACKOFF_MAX, BACKOFF_BASE * BACKOFF_FACTOR ** (_consecutive_429 - 1))
        delay *= random.uniform(0.8, 1.2)
        retry_after = _retry_after_seconds(res)
        if retry_after is not None:
            delay = max(delay, retry_after)
        _blocked_until = max(_blocked_until, time.monotonic() + delay)
        _client = None  # neue Session/Cookies beim nächsten Versuch
        logger.warning("Rate-Limit von Google (%d. in Folge), Cooldown %.0f s", _consecutive_429, delay)

def _fetch(params, client=None):
    """GET mit globalem Cooldown und Backoff bei 429 / Google-'sorry'-Seite. Blockiert ggf. lange."""
    global _consecutive_429
    for _ in range(MAX_RATE_LIMIT_RETRIES + 1):
        _wait_for_cooldown()
        res = (client or _get_client()).get(FLIGHTS_URL, params=params)
        if res.status_code == 429 or "/sorry/" in str(res.url):
            _register_rate_limit(res)
            continue
        with _rl_lock:
            _consecutive_429 = 0
        return res
    raise RuntimeError(f"Rate-Limit: nach {MAX_RATE_LIMIT_RETRIES} Wiederholungen weiterhin HTTP 429")

def _normalize_flight_number(value):
    """'LH805' / 'lh 0805' -> ('LH', '805')."""
    # Airline-Code: IATA (2 Zeichen, mind. ein Buchstabe, z. B. LH, U2, 4U) oder ICAO (3 Buchstaben)
    m = re.fullmatch(r"([A-Z]{2,3}|[A-Z]\d|\d[A-Z])\s*0*(\d{1,4})", str(value or "").strip().upper())
    if not m:
        raise ValueError(f"Ungültige Flugnummer: {value!r}")
    return m.group(1), m.group(2)

def _interstitial(html):
    """Kennung einer Google-Zwischenseite statt Ergebnissen, sonst None.

    ``sgsync`` ist die "Verifying..."-Seite, auf die Google Anfragen umleitet,
    wenn die Session keinen gültigen Consent-Cookie hat. Beide Seiten liefern
    HTTP 200 ohne ``script.ds:1`` und wurden sonst als "keine Flugdaten"
    fehlinterpretiert.
    """
    head = html[:4096]
    if "sgsync" in head or "<title>Verifying..." in html:
        return "sgsync"
    if "consent.google.com" in head:
        return "consent"
    return None

def _load_payload(html):
    """JSON-Array aus <script class="ds:1"> (AF_initDataCallback({... data: [...], sideChannel: {}}))."""
    script = LexborHTMLParser(html).css_first(r"script.ds\:1")
    if script is None:
        kind = _interstitial(html)
        if kind:
            raise RuntimeError(f"Google-Zwischenseite erhalten ({kind}), keine Flugdaten")
        raise RuntimeError("Keine Flugdaten in der Antwort (script ds:1 fehlt)")
    data = script.text().split("data:", 1)[1].rsplit(",", 1)[0]
    if data.endswith("errorHasStatus: true"):
        return None
    return json.loads(data)

def _iter_entries(payload):
    """Einträge aus payload[3][0] ('Beste Flüge') und payload[2][0] ('Weitere Flüge')."""
    for idx in (3, 2):
        block = payload[idx] if len(payload) > idx else None
        if block and block[0]:
            yield from block[0]

MAX_INTERSTITIAL_RETRIES = 3

def _session_cookie(client):
    """SOCS-Cookie der Session (leer/fehlend -> None)."""
    try:
        return client.get_cookies("https://www.google.com").get("SOCS") or None
    except Exception:
        return None

def _refresh_consent_cookie(client):
    """Consent-Cookie aus dem Cookie-Store in die DB schreiben.

    Der Consent-Flow setzt ein frisches SOCS-Cookie. Ohne Rückschreibung in die
    Settings-Tabelle wäre es beim nächsten Prozessstart/Session-Reset weg.
    """
    cookie = _session_cookie(client)
    if not cookie:
        return None
    try:
        conn = connect_db(timeout=5.0)
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('google_consent_cookie', ?)",
            (cookie,),
        )
        conn.commit()
        conn.close()
        logger.info("Google-Consent-Cookie aus der Antwort aktualisiert")
    except Exception as e:
        logger.debug("Consent-Cookie konnte nicht gespeichert werden: %s", e)
    return cookie

def _search_once(params, client):
    """Eine Anfrage; gibt (payload, None) oder (None, Grund) zurück."""
    res = _fetch(params, client=client)
    if res.status_code != 200:
        return None, f"HTTP {res.status_code}"
    if "consent.google.com" in str(res.url):
        return None, "consent"
    kind = _interstitial(res.text)
    if kind:
        return None, kind
    return _load_payload(res.text), None

def _recover_consent(params, reason):
    """Consent-Zustand beenden, damit der nächste Versuch durchkommt.

    Reihenfolge: erst das in der DB hinterlegte (vollwertige) Cookie in die
    Session legen; ist die Session danach immer noch ohne Cookie, den
    Consent-Flow anstoßen, dessen Cookie übernehmen und in der DB hinterlegen.
    """
    client = _get_client()
    if not _apply_cookie(client, _load_cookie()):
        # Ohne Cookie leitet Google zum Consent-Flow um, der ein SOCS-Cookie setzt.
        _fetch(params, client=client)
        _apply_cookie(client, _refresh_consent_cookie(client))

def _search(from_airport, to_airport, date):
    """Suchergebnis-Payload; Zwischenseiten (sgsync/Consent) werden umgangen.

    Google beantwortet Anfragen ohne gültigen Consent-Cookie mit HTTP 200 und
    einer Zwischenseite statt Ergebnissen. Solche Antworten werden erkannt, der
    Consent-Zustand erneuert und die Anfrage höchstens
    ``MAX_INTERSTITIAL_RETRIES``-mal wiederholt.
    """
    q = create_query(flights=[FlightQuery(date=date, from_airport=from_airport, to_airport=to_airport, max_stops=0)], seat="economy", trip="one-way", passengers=Passengers(adults=1), language="de", currency="EUR")
    params = q.params()
    reason = None
    for _ in range(MAX_INTERSTITIAL_RETRIES + 1):
        payload, reason = _search_once(params, _get_client())
        if reason is None:
            return payload
        if reason in ("consent", "sgsync"):
            _recover_consent(params, reason)
            continue
        raise RuntimeError(reason)
    if reason == "consent":
        raise RuntimeError("Google Consent-Seite erhalten (SOCS-Cookie fehlt/ungültig)")
    raise RuntimeError(f"Google-Zwischenseite ({reason}) nach {MAX_INTERSTITIAL_RETRIES} Wiederholungen")

def _extract_prices(payload):
    """Suchergebnis -> {(carrier, number, (y, m, d)): günstigster Preis} für alle Direktflüge."""
    prices = {}
    for k in _iter_entries(payload or []):
        try:
            segments = k[0][2]
            if len(segments) != 1:
                continue
            seg = segments[0]
            # seg[22] = ["LH", "805", None, "Lufthansa"], seg[20] = [2026, 10, 4]
            key = (seg[22][0].upper(), seg[22][1].lstrip("0"), tuple(seg[20]))
            price = k[1][0][1]
            if price is not None:
                prices[key] = min(float(price), prices.get(key, float("inf")))
        except (IndexError, TypeError, AttributeError) as e:
            logger.debug("Eintrag übersprungen: %s", e)
    return prices

def _get_prices(from_airport, to_airport, date):
    """Preistabelle aus dem Cache (max. CACHE_TTL alt) oder frisch von Google. Fehler werden nicht gecacht."""
    key = (from_airport, to_airport, date)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL:
            _cache.move_to_end(key)
            logger.debug("Cache-Treffer %s", key)
            return hit[1]
    prices = _extract_prices(_search(from_airport, to_airport, date))
    with _cache_lock:
        _cache[key] = (time.monotonic(), prices)
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX_ENTRIES:
            _cache.popitem(last=False)
    return prices

def get_flight_price(from_airport, to_airport, date, flight_number):
    """Günstigster Economy-Preis (EUR, 1 Erwachsener) für einen Direktflug.

    date: 'YYYY-MM-DD'. Gibt None zurück, wenn der Flug nicht im Suchergebnis ist.
    Wirft RuntimeError bei HTTP-Fehlern oder Consent-Seite. Bei Rate-Limit (429) wird
    intern mit Backoff gewartet und wiederholt; der Aufruf kann dann lange blockieren.
    Suchergebnisse werden pro Route/Datum bis zu 1 h zwischengespeichert (max. 500 Einträge).
    """
    carrier, number = _normalize_flight_number(flight_number)
    wanted_date = tuple(int(p) for p in date.split("-"))
    prices = _get_prices(from_airport.upper(), to_airport.upper(), date)
    return prices.get((carrier, number, wanted_date))
