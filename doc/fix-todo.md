# SkyBreak — Fix TODO List

Generated from `doc/review-2026-12.md` (review of commit `be09ac5`).
Each item gets its own branch + PR. Items are ordered by priority.

Baseline: `pytest` → 196 passed, 2 skipped. Frontend build → 63.85 kB gzip.

---

## 🔴 Security

- [ ] **S1 — Telegram bot token leaked by `GET /api/settings`**
  - Branch: `fix/settings-secret-leak`
  - `app.py:299-314` returns every `settings` row unfiltered.
  - `_SECRET_KEYS` (app.py:895) exists and `backup_export` filters correctly;
    the filter was never applied here.
  - Fix: filter `_SECRET_KEYS` on GET; expose a `telegram_configured` boolean
    so the UI can still show state without the value.
  - Test: assert token absent from response, boolean present.

- [ ] **S2 — SQL injection in `POST /api/backup/import`**
  - Branch: `fix/backup-import-sqli`
  - `app.py:1082-1091` builds the column list from request-body JSON keys and
    interpolates it raw into SQL. Values are parameterised; identifiers are not.
  - Fix: validate every key against `PRAGMA table_info(<table>)`, reject unknown.
  - Test: injection payload rejected, legitimate import still works.

- [ ] **S3 — No authentication on any endpoint**
  - Branch: `fix/api-shared-secret-auth`
  - No `before_request`, no session, no token anywhere.
  - Fix (per user direction): shared secret between frontend and backend,
    configurable via environment variable. Adapt the example compose file.
  - Design notes:
    - Env var `SKYBREAK_API_KEY`. Empty/unset ⇒ auth disabled (backwards
      compatible for existing local deployments and the test suite).
    - Backend: `before_request` guard on `/api/*` comparing the secret in
      constant time; static assets and `index.html` stay public.
    - Frontend: reads the key from a `window.__SKYBREAK_API_KEY__` value
      injected into `index.html` at container start, and sends it as
      `X-API-Key` on every request.
    - `docker-compose.yml.example`: pass `SKYBREAK_API_KEY` through.

---

## 🟠 Performance

- [ ] **P1 — Full table scan on the turnaround return-leg query**
  - Branch: `perf/to-icao-index`
  - `WHERE to_icao = ?` → `SCAN flights` (EXPLAIN-confirmed).
  - Fix: migration v18 adding `idx_flights_to_departure (to_icao, departure_time)`.
  - Test: migration version bump + query plan uses the index.

- [ ] **P2 — `date()` wrapper defeats the index in `/api/flights`**
  - Branch: `perf/flights-date-range`
  - Fix: rewrite `date(departure_time) = ?` as a range predicate.
  - Test: same results as before, plan uses the index.

- [ ] **P3 — O(n×m) favorite matching in `/api/turnarounds`**
  - Branch: `perf/turnaround-favorite-lookup`
  - `any(... for fav in fav_set)` inside the results loop (app.py:856-863).
  - Fix: precompute a lookup dict keyed on the stable parts.

---

## 🟡 Code style & tests

- [ ] **C1 — No linter or formatter configured**
  - Branch: `chore/add-lint-config`
  - Add ruff config + a CI step; add ESLint-free minimal JS lint or at least
    `lint`/`start`/`test` scripts to package.json.
  - Root cause of the naming/dead-file drift.

- [ ] **C2 — Vacuous tests**
  - Branch: `chore/remove-vacuous-tests`
  - `test_trip_mindays.py` is a literal `pass` placeholder (can never fail).
  - `test_story2_job.py` asserts nothing and hits the network.

- [ ] **C3 — Duplicated timezone-duration logic**
  - Branch: `refactor/duration-helper`
  - app.py:471-528 repeats ~25 lines for the return leg; lines 492-495 have two
    identical branches under `if dep.tzinfo and arr.tzinfo:`.
  - Fix: extract `_duration_minutes(dep, arr, tz_from, tz_to)`.

- [ ] **C4 — Dead frontend components**
  - Branch: `chore/remove-dead-components`
  - `Layout.jsx` and `AirportsTab.js` have zero importers.

- [ ] **C5 — Connection handling inconsistent (leaks on exception)**
  - Branch: `refactor/db-context-manager`
  - 42 raw `connect_db()` vs 3 `connection()` ctx-mgr uses; `conn.close()` is
    not in `finally`, so exceptions leak connections.

- [ ] **C6 — Stale comments / PEP8 nits**
  - Branch: `chore/comment-cleanup`
  - app.py:1125 references "line 65" (now 77); stray `# Batch restructuring
    implemented` at EOF; missing blank line before the decorator at app.py:85.

---

## 🟡 Ops & deployment

- [ ] **O1 — Unpinned dependencies**
  - Branch: `chore/pin-requirements`
  - 9 of 10 deps in `requirements.txt` are unpinned → non-reproducible builds.

- [ ] **O2 — README errors**
  - Branch: `fix/readme-accuracy`
  - Claims port 5000 (actual 80); tells users `npm start` (no such script).

- [ ] **O3 — `docker-compose.yml.example` breaks schedulers**
  - Branch: `fix/compose-example-command`
  - Uses `flask --app skybreak/app run`, bypassing `__main__`, so the price and
    refresh schedulers never start.

- [ ] **O4 — Container runs as root, no healthcheck**
  - Branch: `chore/docker-hardening`
  - Add `HEALTHCHECK` against `/api/health`; add a non-root `USER`.

- [ ] **O5 — CI branch filter misses actual branch names**
  - Branch: `ci/fix-branch-filter`
  - `[main, 'story-*', 'fix-*', 'bugfix*']` does not match `feature/*`,
    `chore/*`, `perf/*`, `refactor/*`.

---

## 🟡 Documentation

- [ ] **D1 — `architecture.md` misses 4 shipped features**
  - Branch: `docs/architecture-refresh`
  - No mention of health dashboard, Telegram notifications, backup/export, or
    the auto-refresh scheduler. Still lists AirportsTab as a tab. Omits
    `destination_targets`, `notifications`, `price_runs`, `scrape_runs`,
    `trip_price_quotes`.

- [ ] **D2 — Python version mismatch in docs**
  - Branch: `docs/architecture-refresh` (same PR as D1)
  - Dockerfile + CI use 3.11; architecture.md claims 3.13.

---

## Larger refactors (NOT in this pass)

Deliberately deferred — too large for one autonomous PR each:

- [ ] **A1 — Split `skybreak/app.py` (1132 lines, 40+ routes) into Blueprints**
- [ ] **A2 — Mixed-language identifiers** (German in `find_short_trips`,
      `get_flight_price.py`, `kayak_direct.py`)
- [ ] **A3 — Design tokens** (365 hardcoded hex colors, 28 distinct values)
- [ ] **A4 — Frontend fetch error handling** (only 14/34 check `res.ok`)
- [ ] **A5 — Accessibility** (2 `aria-*` attrs total, no `role=`, no focus trap)

---

## Progress log

| Item | Branch | PR | CI | Merged |
|---|---|---|---|---|
| S1 | `fix/settings-secret-leak` | | | |
| S2 | `fix/backup-import-sqli` | | | |
| S3 | `fix/api-shared-secret-auth` | | | |