# SkyBreak — Fix TODO List

Generated from `doc/review-2026-12.md` (review of commit `be09ac5`).
Each item gets its own branch + PR. Items are ordered by priority.

Baseline: `pytest` → 196 passed, 2 skipped. Frontend build → 63.85 kB gzip.

---

## 🔴 Security

- [x] **S1 — Telegram bot token leaked by `GET /api/settings`**
  - Branch: `fix/settings-secret-leak`
  - `app.py:299-314` returns every `settings` row unfiltered.
  - `_SECRET_KEYS` (app.py:895) exists and `backup_export` filters correctly;
    the filter was never applied here.
  - Fix: filter `_SECRET_KEYS` on GET; expose a `telegram_configured` boolean
    so the UI can still show state without the value.
  - Test: assert token absent from response, boolean present.

- [x] **S2 — SQL injection in `POST /api/backup/import`**
  - Branch: `fix/backup-import-sqli`
  - `app.py:1082-1091` builds the column list from request-body JSON keys and
    interpolates it raw into SQL. Values are parameterised; identifiers are not.
  - Fix: validate every key against `PRAGMA table_info(<table>)`, reject unknown.
  - Test: injection payload rejected, legitimate import still works.

- [x] **S3 — No authentication on any endpoint**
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

- [x] **P1 — Full table scan on the turnaround return-leg query**
  - Branch: `perf/to-icao-index`
  - `WHERE to_icao = ?` → `SCAN flights` (EXPLAIN-confirmed).
  - Fix: migration v18 adding `idx_flights_to_departure (to_icao, departure_time)`.
  - Test: migration version bump + query plan uses the index.

- [x] **P2 — `date()` wrapper defeats the index in `/api/flights`**
  - Branch: `perf/flights-date-range`
  - Fix: rewrite `date(departure_time) = ?` as a range predicate.
  - Test: same results as before, plan uses the index.

- [x] **P3 — O(n×m) favorite matching in `/api/turnarounds`**
  - Branch: `perf/turnaround-favorite-lookup`
  - `any(... for fav in fav_set)` inside the results loop (app.py:856-863).
  - Fix: precompute a lookup dict keyed on the stable parts.

---

## 🟡 Code style & tests

- [x] **C1 — No linter or formatter configured**
  - Branch: `chore/add-lint-config`
  - Add ruff config + a CI step; add ESLint-free minimal JS lint or at least
    `lint`/`start`/`test` scripts to package.json.
  - Root cause of the naming/dead-file drift.

- [x] **C2 — Vacuous tests**
  - Branch: `chore/remove-vacuous-tests`
  - `test_trip_mindays.py` is a literal `pass` placeholder (can never fail).
  - `test_story2_job.py` asserts nothing and hits the network.

- [x] **C3 — Duplicated timezone-duration logic**
  - Branch: `refactor/duration-helper`
  - app.py:471-528 repeats ~25 lines for the return leg; lines 492-495 have two
    identical branches under `if dep.tzinfo and arr.tzinfo:`.
  - Fix: extract `_duration_minutes(dep, arr, tz_from, tz_to)`.

- [x] **C4 — Dead frontend components**
  - Branch: `chore/remove-dead-components`
  - `Layout.jsx` and `AirportsTab.js` have zero importers.

- [x] **C5 — Connection handling inconsistent (leaks on exception)**
  - Branch: `refactor/db-context-manager`
  - 42 raw `connect_db()` vs 3 `connection()` ctx-mgr uses; `conn.close()` is
    not in `finally`, so exceptions leak connections.

- [x] **C6 — Stale comments / PEP8 nits**
  - Branch: `chore/comment-cleanup`
  - app.py:1125 references "line 65" (now 77); stray `# Batch restructuring
    implemented` at EOF; missing blank line before the decorator at app.py:85.

---

## 🟡 Ops & deployment

- [x] **O1 — Unpinned dependencies**
  - Branch: `chore/pin-requirements`
  - 9 of 10 deps in `requirements.txt` are unpinned → non-reproducible builds.

- [x] **O2 — README errors**
  - Branch: `fix/readme-accuracy`
  - Claims port 5000 (actual 80); tells users `npm start` (no such script).

- [x] **O3 — `docker-compose.yml.example` breaks schedulers**
  - Branch: `fix/compose-example-command`
  - Uses `flask --app skybreak/app run`, bypassing `__main__`, so the price and
    refresh schedulers never start.

- [x] **O4 — Container runs as root, no healthcheck**
  - Branch: `chore/docker-hardening`
  - Add `HEALTHCHECK` against `/api/health`; add a non-root `USER`.

- [x] **O5 — CI branch filter misses actual branch names**
  - Branch: `ci/fix-branch-filter`
  - `[main, 'story-*', 'fix-*', 'bugfix*']` does not match `feature/*`,
    `chore/*`, `perf/*`, `refactor/*`.

---

## 🟡 Documentation

- [x] **D1 — `architecture.md` misses 4 shipped features**
  - Branch: `docs/architecture-refresh`
  - No mention of health dashboard, Telegram notifications, backup/export, or
    the auto-refresh scheduler. Still lists AirportsTab as a tab. Omits
    `destination_targets`, `notifications`, `price_runs`, `scrape_runs`,
    `trip_price_quotes`.

- [x] **D2 — Python version mismatch in docs**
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
| S1 | `fix/settings-secret-leak` | #90 | pass | `0280f21` |
| S2 | `fix/backup-import-sqli` | #91 | pass | `0821eb8` |
| S3 | `fix/api-shared-secret-auth` | #92 | pass | `563a573` |
| P1 | `perf/to-icao-index` | #93 | pass | `e8c22a1` |
| O3 | `fix/compose-command` | #94 | pass | `9eb9c44` |
| O2 | `fix/readme-accuracy` | #95 | pass | `595af77` |
| P2 | `perf/flights-date-range` | #96 | pass | `8442404` |
| P3 | `perf/turnaround-favorite-lookup` | #97 | pass | `ccf6e26` |
| — | `fix/airport-lookup-null-code` | #98 | pass | `14e7007` |
| C1 | `chore/add-lint-config` | #100 | pass | `7f9265b` |
| C2 | `chore/remove-vacuous-tests` | #101 | pass | `81ba3f6` |
| C3 | `refactor/duration-helper` | #102 | pass | `8a5ec1f` |
| C4 | `chore/remove-dead-components` | #103 | pass | `9093931` |
| C5 | `refactor/connection-context-manager` | #104 | pass | `6283754` |
| C6 | `chore/comment-cleanup` | #105 | pass | `3b5e203` |
| O1 | `chore/pin-requirements` | #106 | pass | `7245106` |
| O4 | `chore/docker-hardening` | #107 | pass | `3a8dbdc` |
| O5 | `ci/fix-branch-filter` | #108 | pass | `1f2d19c` |
| D1+D2+D3 | `docs/architecture-refresh` | #109 | pass | `bd928d7` |
| S4 | `fix/api-auth-frontend-headers` | #99 | pass | `767bb99` |

Baseline at review time was 196 passed / 2 skipped; the suite is now
**315 passed / 2 skipped**.

### Notes from the fixes

- **S3** added an optional shared secret (`SKYBREAK_API_KEY`). Unset means no
  auth, so existing single-user deployments keep working; set it to require a
  matching `X-API-Key` header on `/api/*`.
- **S4** was the frontend half of S3 and shipped broken: the `window.fetch`
  interceptor rebuilt `init.headers` as a plain object, so a caller passing a
  `Headers` instance lost its headers and every request 401'd once the key was
  set. The backend guard alone could not catch it — the new tests run the real
  module in node against a fake `window`.
- **P1** needed migration v18 (`idx_flights_to_departure`); verified the plan
  changed from `SCAN flights` to `SEARCH ... USING COVERING INDEX`.
- **O3** was a real bug, not a doc typo: `flask --app skybreak/app run` never
  executes the `__main__` block, so both schedulers silently never started.
- **O2** used CRA's built-in `proxy` field. An earlier revision added
  `http-proxy-middleware` as a devDependency, which forced a lockfile
  regeneration that broke `npm ci` in the Docker build (old npm in the image
  rejected the pruned nested `yaml` entry).
- **P2** replaced `date(departure_time) = ?` with a half-open range: 14.0ms →
  4.8ms on a 60k-row table, same rows returned.
- **P3** indexed the favorite match by `(dest, out_f, ret_f)`: 2567.7ms → 4.1ms
  on 5000×5000, identical flags. Covered by characterization tests so the
  refactor is provably behaviour-preserving.
- **#98** (found during the review, not in the original list) guarded
  `fetch_airport_name()` against a NULL code — one flight row with a NULL
  `destination_icao` used to 500 the whole `/api/flights` endpoint.
- **C5** — `list_favorites` never closed its connection at all, so every
  request leaked one. The new lifecycle tests count opened vs. released
  connections per route, including the error path.
- **O1** — `airportsdata` is pinned to `20260905` on purpose: every later
  release declares `requires-python >=3.12` and cannot install on the 3.11
  image used by the Dockerfile and CI.
- **O4** — a non-root process cannot bind port 80, so the port became
  configurable via `PORT` (default 80, unchanged locally) and the container
  listens on 8080. The compose example maps `8088:8080`.

### Found while fixing (not in the original review)

- ~~`fetch_airport_name()` in `skybreak/airport_lookup.py` calls `code.upper()`
  with no `None` guard.~~ **Fixed in #98.** `flights.destination_icao` is
  nullable and is passed straight in from `/api/flights`, so a row with a NULL
  destination 500'd the endpoint.