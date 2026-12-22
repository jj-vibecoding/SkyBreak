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
# Backend (listens on port 80; use a venv or sudo if port 80 is privileged)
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