# SkyBreak

**SkyBreak: Plan your quick airplane getaways**

A tool for planning short trips and weekend getaways by air.

## Features
- ✈️ **Airport Management** — Add, list, and delete monitored airports with IATA validation
- 🛫 **Flight Schedule** — Browse departures/arrivals with date filtering; fetch latest data on demand
- 🧳 **Trip Planning** — Search turnarounds (outbound + return) with configurable weekdays, times, and trip duration
- ⭐ **Favorites** — Save trips, track price history, view interactive charts
- 💰 **Price Monitoring** — Automatic background price checks at configurable intervals
- 🔍 **Saved Search Configs** — Save and reload named trip search configurations (server-side)
- 📱 **Responsive UI** — Works on desktop and mobile with localStorage persistence

## Quick Start (Docker — recommended)
```bash
git clone https://github.com/jj-vibecoding/SkyBreak.git
cd SkyBreak
docker compose up -d --build
```
The app is served on http://localhost:8088 (API + frontend, single container).
Flight data and settings persist in the mounted `/data` volume.

## Container User (PUID / PGID)
The container drops root and runs as uid/gid `1001` by default. Because `/data`
is a host bind mount, the process has to run as an id that may write to it —
otherwise every SQLite write fails (the app still serves reads, so it looks
healthy while the database is effectively read-only).

Match the ids to the owner of the mount directory:

```bash
ls -ld /opt/skybreak        # who owns it?
id -u && id -g              # your own ids
```

Then pass them through:

```bash
PUID=$(id -u) PGID=$(id -g) docker compose up -d
```

or export `PUID`/`PGID` beforehand — both compose files read them with a
`1001` fallback. Alternatively, chown the mount to the default instead:

```bash
sudo chown -R 1001:1001 /opt/skybreak
```

Note: the identity is applied by `docker/entrypoint.sh` at start-up, because
Docker's `USER` directive is build-time only and cannot read an environment
variable. A side effect is that `docker exec` no longer inherits the app's
user, so pass it explicitly when debugging:

```bash
docker exec -u "$(id -u):$(id -g)" -it skybreak sh
```

The flight scraper writes its intermediate `<IATA>_direct.json` files into
`$SKYBREAK_TMP_DIR` (default `/tmp/skybreak-scratch`, created writable in the
image). It must not fall back to the working directory: `/app` is owned by the
build-time user, so an unprivileged process cannot write there, and the refresh
scrape would then save 0 flights for every airport — which empties the Trip
search, since it only matches future departures. Override the variable if you
mount something else as writable:

```yaml
environment:
  - SKYBREAK_TMP_DIR=/data/scratch
```

## API Authentication (optional)
By default the API is open. Set a shared secret to require it:

```bash
export SKYBREAK_API_KEY="$(openssl rand -hex 32)"
docker compose up -d
```

When `SKYBREAK_API_KEY` is set:
- every `/api/*` request must send the key as an `X-API-Key` header, or it gets
  a `401`;
- the key is injected into `index.html` at page load, so the bundled frontend
  authenticates itself automatically — no extra configuration in the browser;
- the SPA shell and static assets stay public so the page can load.

Leaving the variable empty (or unset) disables the check, which keeps local
development and the test suite working unchanged. Prefer enabling it whenever
port 8088 is reachable from anything other than localhost.

## Development Setup
```bash
# Backend (listens on port 80 by default; set PORT to run unprivileged)
pip install -r requirements-dev.txt
python -m skybreak.app          # API on port 80, DB via DB_FILE env var

# Frontend (dev server on port 3000, proxies /api/* to the backend)
cd frontend && npm install && npm start
```

The dev proxy target is the `proxy` field in `frontend/package.json`. Change it
if the backend runs on a different port.

To build the frontend and serve it from Flask (the production layout):
```bash
cd frontend && npm ci && npm run build
FRONTEND_BUILD_DIR=frontend/build python -m skybreak.app
```

## Tests
```bash
python -m pytest tests/ -v --tb=short
```

## License
MIT