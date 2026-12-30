# Project Memory - SkyBreak (vacation)
- Stack: React frontend, Flask backend, SQLite DB at /data/skybreak.db
- Docker: socket at /var/run/docker.sock (sudo needed); image skybreak-local
- Design docs: doc/designs/ and doc/plans/ deleted per user; architecture.md updated
- DB init: container handles (not Dockerfile); init_db creates schema + migrates
- Cleanup protocol: rm -rf test containers/volumes; keep production image

# DB Access Layer (2026-10-29)
- skybreak/db.py is the single DB entry point: db_path() (call-time DB_FILE read), connect_db(timeout=30.0), connection() ctx-mgr, get_setting/set_setting.
- All source modules (app, airport, scraper_job, flight_prices, get_flight_price, db_migrate) open via db.py — NO raw sqlite3.connect / module-level DB_FILE constant outside db.py.
- db_migrate.apply_migrations(path=None): path defaults to db_path(); pass explicit path to migrate a specific file without env mutation (used by migration tests).
- get_setting/set_setting live in db.py (the settings table's home), not airport.py.
- Schema fully owned by db_migrate migration_v1..v12 (version-tracked in db_version table); no runtime DDL in data path.
- Tests set DB_FILE via conftest BEFORE import (call-time read is required; import-time capture breaks the harness).
- Dead-import sweep: AST check of skybreak/*.py + tests/*.py should report 0 unused imports.

# Frontend Structure (2026-11-09)
- App.js is a thin shell: routing + responsive sidebar + shared airport list + scrape-status poll.
- Nav tabs: Favorites, Search Trips, Flights, Settings, Status (Airports removed — merged into Flights).
- Per-tab components (frontend/src/components/): FlightsTab (owns flightData + airport management: add/remove/refresh), TripsTab, SettingsTab, FavoriteTripPrices (owns ChartModal).
- AirportsTab.js exists as dead file; no longer imported anywhere. Airport management is in FlightsTab with add form, remove buttons, and per-airport refresh button.
- Hooks (frontend/src/hooks/): useActiveTab(NAV) = tab routing, useAirports() = shared list + airportNames.
- utils/format.js: formatTime + formatTripDateTime (deduped the repeated IIFEs).
- Dead code removed: FavoriteTrips() def, checkScrape helper, `import Layout` (Layout was imported but NEVER used — pre-existing dead import).
- ORPHAN: frontend/src/components/Layout.jsx is now fully unused (zero imports). Left in place awaiting user call to delete.
- Build gate: `npm run build` in frontend/ (node_modules present; frontend/build is gitignored, served by Flask /app/frontend/build).
- tests/test_app_integration.py enforces the new wiring (asserts tab imports in App.js, ChartModal in FavoriteTripPrices, NO `import Layout`).
- Frontend has NO test framework (no jest/RTL) — verification is `npm run build` + browser smoke test only.
- CI on main PRs: .github/workflows/ci.yml runs `npm ci && npm run build` + `python -m pytest tests/`.
- Refactor landed as commit 92db11c (branch feature/refactor-db-app-frontend), PR #74 to main; CI passed (2m27s).
# WICHTIG — NIE LIVE PATCHEN
- DB-/Container-Patche sind VERBOTEN.
- Jede Migration, jede Settings-Änderung, jede Schema-Fix muss im Quellcode (init_db.py, scraper_job.py, app.py) stehen und durch Image-Deploy + Container-Neustart wirken.
- Wenn fetch_max_months / DB-Setting fehlt: im Code ergänzen, nicht via sqlite3 im laufenden Container.
- Wenn API 404 / DB leer: Code prüfen (route, query, Migration), nicht Container-Daten händisch editieren.
- Nach jedem Code-Change: docker build + docker rm + docker run (neues Image, neuer Container).
- Agents.md / MEMORY.md muss diese Regel enthalten, damit nicht wiederholt wird.

- NIE LIVE PATCHEN (DB/Container-Edits verboten).
- Migrationen/Schema-Fixes NUR im Code (init_db.py/scraper_job.py/app.py), dann docker build + redeploy.
- fetch_max_months = 1 muss als DB-Setting (init_db/settings) + Env-Var gesetzt sein.
- API 404 (scrape-status): Route in app.py ergänzen, nicht Container editieren.
- Insert-Konflikte: INSERT statt INSERT OR IGNORE, wenn DB leer / keine Konflikte erwartet.

# GitHub Auth Token
GITHUB_PERSONAL_ACCESS_TOKEN set for GitHub API access (gh / curl).
Use GH_TOKEN=\$GITHUB_TOKEN for gh CLI operations.
Token masked in output; never commit raw value.

# Container Config (2026-09-25)
- Port: 8088 (mapped to container 80)
- Mount: /opt/skybreak (DB_FILE=/opt/skybreak/skybreak.db)
- Container name: flightbreak
- Image: skybreak-local

# Repo Cleanup (2026-11-02)
- GitHub user renamed Julian-VibeCoder -> jj-vibecoding; origin remote + README clone URL + docker-compose.yml.example GHCR ref updated, pushed to main. CI workflows use ${github.repository} dynamically so no hard refs.
- Cleanup commit on branch chore/repo-cleanup-2026-11 (pushed to origin): removed root memory.md (stale schema-v1 doc), untracked TST_direct.json + gitignored *_direct.json/flights.json, CI frontend build now hard-fails (removed || echo swallow), README Quick Start fixed to docker compose, removed dead tests/frontend/*.jsx stubs.
- Local state cleaned: 72 stale remote-tracking refs pruned (remote only ever had main), 12 local branches deleted (all content in main via squash merges), all 6 stashes dropped. Kept main + work branch only.

# Favorites Sort Fix (2026-11-02)
- PR #77 merged to main (d12d399): FavoriteTripPrices A→Z group sort uses dest_city_country (city name), not IATA code; fallback to IATA if no city data.
- Takes effect only after docker image rebuild + container restart (no live patching).

# GHCR Cleanup Fix (2026-11-02)
- Root cause of 404: GitHub container-package API is NAMESPACE-scoped (/users/{owner} or /orgs/{org}/packages/container/<pkg>), NOT repo-scoped (/repos/{o}/{r}/... returns 404). Package name must be lowercase (ghcr stores 'skybreak' for repo SkyBreak).
- Fix in .github/workflows/ghcr-cleanup.yml: detect owner type via /repos/{repo} owner.type, build API base accordingly, lowercase PKG. Pushed direct to main as 0e48fa2; verified via workflow_dispatch run (deleted 8 stale versions, kept 'main').

# Trip Search Configs (2026-11-02)
- Feature branch feature/trip-search-configs, commit 9cfa48b: named save/load/delete of trip search on Trips tab.
- Persisted in browser localStorage key `skybreak.tripSearchConfigs.v1` — NOT SQLite (user requirement). No backend/DB change.
- Saved fields exactly: startWeekdays, endWeekdays, maxDepToDest, minRetDep, minTripDays, maxTripDays. Airport + date range EXCLUDED by design (stays as-is on load).
- Files: frontend/src/utils/tripConfigs.js (pure helpers, storage injected), hooks/useTripConfigs.js, TripsTab "Saved Search Configs" block; tests/test_trip_search_configs.py runs the real module via Node ESM against in-memory localStorage.
- Names compare case-insensitively (upsert/delete); corrupt JSON tolerated (returns []). Deploy = npm build + image rebuild + container restart (no live patch).

# Trip Search Configs — Merged (2026-11-02)
- PR #78 squash-merged to main as fc72032; CI green (test job 2m44s, frontend build + pytest). Feature branch deleted.
- Takes effect in the running app only after docker image rebuild + container restart (no live patching).

# Trip Search Configs — DB Persistenz (2026-11-03)
- Branch feature/trip-search-configs-db, commit 0d03019 (lokal, noch kein PR/Push).
- localStorage -> SQLite: Tabelle trip_search_configs (Migration v13, name UNIQUE COLLATE NOCASE).
- Backend: skybreak/trip_configs.py (sanitize_config/list_configs/save_config/delete_config),
  Routen GET+POST /api/trip-configs, DELETE /api/trip-configs/<name> in app.py.
- save_config gibt None zurück (kein Exception) -> Route mappt auf 400. Upsert uebernimmt
  auch die Name-Schreibweise (name = excluded.name), damit UI-Load/Delete (exakter Name) passt.
- Frontend: utils/tripConfigs.js bleibt rein (kein fetch) - migrateLegacyConfigs(storage, post)
  ist dort, Fetch wird vom Hook injiziert -> Node-Tests testen die echte Uebernahme.
  writeTripConfigs entfernt (tot). Hook liefert jetzt loading/error und async save/remove.
- Uebernahme: alte localStorage-Eintraege werden einmalig POSTet, Key dann entfernt; bei
  Fetch-Fehler bleibt der Key (Retry).
- Tests: tests/test_trip_search_configs_db.py (neu, 27), test_trip_search_configs.py nutzt
  seed()-Helper statt writeTripConfigs, test_db_migration.py Version 12 -> 13.
- Node-Tests in pytest: Top-Level-await erlaubt, Top-Level-return NICHT.
- 85 passed, 2 skipped (docker daemon / playwright server - vorbestehend). npm build gruen.
- PR #79 SQUASH-MERGED to main as 7dfca1a (async merge API, sha-pinned). CI green: frontend "Compiled
  successfully", pytest 86 passed / 1 skipped (CI hat Docker-Daemon, nur Playwright-Skip).
  Feature branch geloescht (remote + lokal); main lokal = origin/main; 85 passed/2 skipped lokal.
- gh CLI braucht hier explizit GH_TOKEN=... vor dem Befehl (GITHUB_TOKEN reicht nicht automatisch).

# Responsive Frontend Fix (2026-11-05)
- Symptom "nur dunkelblauer Hintergrund am iPhone" = veraltetes Bundle im Container, NICHT ein Disk-Bug: `useEffect`-Import war auf Disk schon gefixt. Root Cause immer erst per neuem Build + Container-Recreate verifizieren.
- useConfirm/ToastProvider (Dialogs.js): Jede Komponente, die showConfirm() nutzt, MUSS ihr eigenes <ConfirmDialog/> im Root rendern — sonst löst das Promise nie auf (UI friert). ToastProvider hört auf window CustomEvent "showToast".
- ChartModal: SVG viewBox muss responsive sein (getChartWidth = min(innerWidth-48,720)); Punkte/Tooltip-Clamp/Legende skalieren damit; Legende < 480px unter den Chart.
- Container skybreak-skybreak-1 wurde mit plain `docker run` gestartet (kein Compose-Label). Identische Config: -p 8088:80 -v /opt/skybreak/:/data/ -e DB_FILE=/data/skybreak.db, image skybreak-local, cmd python -m skybreak.app.

# Full Project Review (2026-12-22) — see .openhands/memory/2026-12-22.md
- Review-only (no source changed); report at `doc/review-2026-12.md`. Baseline: pytest 196 passed/2 skipped, bundle 63.85 kB gzip.
- 3 security holes reproduced LIVE via Flask test_client (not inferred): (1) `GET /api/settings` returns the Telegram bot token unfiltered — `_SECRET_KEYS` exists at app.py:895 and backup_export filters correctly, the filter was just never applied on this route; (2) SQL injection in `POST /api/backup/import` — column list built from request-body JSON keys and interpolated raw (values ARE parameterised, identifiers are not); (3) no auth on any endpoint.
- Exploit-testing gotcha: the first two injection attempts failed on binding-count mismatch (ProgrammingError), which `except Exception: pass` then swallows. A silent failure there is NOT evidence of safety — align the bindings to prove the sink.
- Perf, EXPLAIN-confirmed: `WHERE to_icao = ?` in find_short_trips = full table scan (no to_icao-leading index; idx_fluege_matching starts with airport_icao). `/api/flights?date=` wraps the column in `date()` so the index is only partly used. Do NOT re-optimize list_favorites — the N+1 fixes (09319de, 518b66a) genuinely landed.
- Debt hotspots: app.py = 1132 lines / 40+ routes; 42 raw `connect_db()` vs 3 `connection()` ctx-mgr uses (leaks on exception since close() isn't in finally); 365 hardcoded hex colors vs a 15-class global.css; NO linter/formatter configured anywhere (root cause of the drift); 9/10 requirements.txt deps unpinned.
- Dead files still awaiting a user delete decision: frontend/src/components/Layout.jsx + AirportsTab.js (both zero importers).
- README is wrong 3 ways: claims port 5000 (actual 80), tells users `npm start` (no such script), and docker-compose.yml.example's `flask --app` command bypasses `__main__` so schedulers never start.
- architecture.md misses 4 shipped features entirely (health dashboard, Telegram, backup/export, refresh scheduler).

# Review Fixes Landed (2026-12-22) — details in .openhands/memory/2026-12-22.md
- Merged: #90 S1, #91 S2, #92 S3, #93 P1, #94 O3, #95 O2, #96 P2, #97 P3, #98 NULL airport code.
  `doc/fix-todo.md` "Progress log" table is the source of truth. Suite: 196 -> 259 passed.
- WICHTIG lockfile: NEVER regenerate frontend/package-lock.json casually. Dockerfile runs
  `npm ci` on an OLD npm (python:3.11-slim + apt nodejs); local npm is 12.2.2. npm 12 prunes
  the nested `node_modules/tailwindcss/node_modules/yaml` entry -> CI fails with
  `EUSAGE ... Missing: yaml@2.9.1`. Local `npm ci` passes but CI breaks.
  Prefer zero-lockfile-change fixes: CRA's built-in `"proxy"` field in package.json needs no dep.
- `/api/turnarounds` maps to `find_short_trips()` (there is no `list_turnarounds`).
  favorite_trips has a UNIQUE constraint on the match columns, so duplicates are impossible.
  Favorite-match permissiveness lives on the RESULT side, not the favorite side.
- Remaining fix-todo items: C1-C6 (code style), O1/O4/O5 (ops), D1/D2 (docs), A1-A5 (architecture).
  D2 = architecture.md claims Python 3.13 while Dockerfile/CI use 3.11.

# fix-todo C/O/D Closed (2026-12-22, session 2) — details in .openhands/memory/2026-12-22.md
- C1-C6, O1, O4, O5, D1+D2, D3 all committed on stacked branches (NOT pushed/merged — user did not ask).
  HEAD = docs/architecture-refresh. Suite 306 passed / 2 skipped. Only A1-A5 (architecture) remain.
- O4 gotcha: a non-root container cannot bind 80, so `PORT` became configurable (default 80) and the
  container listens on 8080; compose maps 8088:8080. `tests/test_readme_accuracy.py` parses app.py for
  the port with a regex that only matched a literal digit — it had to learn `get("PORT", "80")`.
- O1 gotcha: airportsdata is pinned to 20260905 because every later release declares requires-python
  >=3.12 and the image is 3.11.
- Do NOT trust a full-suite count taken while the workspace is shared with another session — the
  "315" figure included that session's uncommitted files; the real number is 306.

# Healthcheck/Auth Fix (2026-12-22, session 3) — details in .openhands/memory/2026-12-22.md
- "503 everywhere" was NOT the app: `before_request` guarded /api/health too, the Dockerfile
  HEALTHCHECK sends no X-API-Key -> 401 -> container permanently `unhealthy` -> proxy drops it.
  Fix: `_PUBLIC_API_PATHS` frozenset + EXACT-path check (not a prefix — /api/health/extra stays 401).
- Docker socket needs `sudo -n docker ...` here (uid 10001, socket root:docker 0660, docker group empty).
- The live container is compose-managed from /app/data/stacks/Docker/skybreak/compose.yaml, a path that
  does NOT exist in this sandbox -> it cannot be redeployed from here. Verify image changes with a
  throwaway container on --network skybreak_default, then wait ~35s for the healthcheck to flip.
- OPEN RISK: /api/flights with no filter returns 199 MB JSON / ~5s (DB 212 MB, 425k flights, FRA 290k).
  Frontend always sends ?date= so it is latent. User has not chosen limit vs mandatory filter yet.
- Werkzeug dev server is threaded here: a slow request does NOT block /api/health. The dev-server
  warning is cosmetic; gunicorn/waitress migration stays optional.

# Configurable container uid/gid (2026-12-23) — details in .openhands/memory/2026-12-23.md
- Docker `USER` is BUILD-TIME only and cannot read an env var -> a configurable runtime identity
  REQUIRES an entrypoint. `python:3.11-slim` ships `setpriv` but NOT gosu/su-exec.
  Working drop: `setpriv --reuid= --regid= --clear-groups --inh-caps=-all -- "$@"` (verify `CapEff: 0`).
- Side effect: with no `USER` directive, `docker exec` runs as root. Documented in README.
- SANDBOX: the Docker daemon is in a separate mount namespace, so bind mounts from sandbox paths
  are NOT shared — you cannot reproduce a host-owned /data mount from here. Test a foreign uid
  with a named volume chowned as root; note named volumes get the image's /data ownership (1001)
  re-applied on every mount, which is NOT a code bug (bind mounts keep host ownership).
- docker-compose.yml had a stale `8088:80` since O4 (app moved to 8080); fixed.
- SHIPPED as PR #111, squash-merged to main as `7b156e3` (2026-12-23). CI green, suite 335 passed/2 skipped.
- Repo convention: recent PRs (#106-#111) are SQUASH-merged, not merge commits — use `gh pr merge --squash`.

# Scraper adds no flights (2026-12-30, PR #114 `8654c64`) — details in .openhands/memory/2026-12-30.md
- Root cause was NOT the CWD (#112/#113) but scratch-dir OWNERSHIP: the image
  pre-creates `/tmp/skybreak-scratch` for uid 1001, the container runs PUID=1009,
  and `_scratch_dir()`'s `chmod 0700` fails silently for a non-owner -> it
  returned an unwritable dir -> child PermissionError -> 0 flights.
- Rule: never re-permission a directory you did not create; probe with a real
  write and fall back to `tempfile.mkdtemp`.
- `flights` has NO unique constraint and `_clear_month` runs before the child,
  so `_save_kayak` now dedupes on (date, flight_number, from, to, departure).
- In-container experiments: `docker cp` + `setpriv --reuid=<PUID>` reproduces the
  runtime identity, but a stale `/tmp/__pycache__` serves the OLD module — clear it.
- STILL OPEN (ops): the live container runs the pre-#114 image; it must be
  rebuilt/restarted and a scrape run to repopulate future flights.

# Trip search empty: scraper scratch file (2026-12-30) — details in .openhands/memory/2026-12-30.md
- "Trip search returns nothing but the log shows 200" = the endpoint is fine, the DATA is gone:
  every `flights.departure_time` was in the past, so `/api/turnarounds` correctly returned count 0.
- Cause: #111's unprivileged container made `/app` (the CWD) unwritable for the app uid, and
  `kayak_direct.py` defaults its output to `<IATA>_direct.json` relative to the CWD -> PermissionError
  -> returncode 1 -> `_import_kayak_json` finds nothing -> `_clear_month` had already deleted the rows.
- `scrape_all_airports` swallowed the per-airport error and still logged `status='ok'`, so the run
  looked green. Non-zero returncodes now force `status='failed'`.
- GOTCHA: `os.access(path, W_OK)` returns True for a non-owner on a 755 dir — it LIES. Probe with a
  real `open(...,'w')` instead.
- `/api/turnarounds` without `start_airport` returns 0 by construction (`airport_icao = ''`).
- Container port 8088 and its IP are NOT reachable from this sandbox; use `sudo -n docker logs/exec`.
- SHIPPED as PR #112, squash-merged to main as `22dc462` (2026-12-30). Both CI jobs green,
  suite 352 passed / 2 skipped on merged main.
- FOLLOW-UP BUG in my own #112 fix, caught only by running the redeployed container: moving the
  child CWD to the scratch dir broke the RELATIVE script path `skybreak/kayak_direct.py` and
  `PYTHONPATH="."` -> `can't open file '<scratch>/skybreak/kayak_direct.py'`, returncode 2,
  7/7 airports failed. Fixed in PR #113 (`111e2f6`): absolute `_KAYAK_SCRIPT` + absolute
  `PYTHONPATH` from the package root. Suite 358 passed / 2 skipped.
- LESSON: when you change a subprocess CWD, every relative path in that argv/env dies with it.
  `tests/test_scraper_subprocess_paths.py` now resolves argv the way the child does and really
  runs the interpreter, so this class of bug cannot ship silently again.
- STILL OPEN (ops, not code): the live container runs the image from BEFORE #113 -> it must be
  rebuilt + restarted again, and a successful scrape must run to repopulate the deleted flights.

# Scraper scratch dir must be STABLE, not just writable (2026-12-30, PR #115 `9c97063`)
- `_scratch_dir()` is called 3x per airport-month (`-o` path, child `cwd`, import path). A
  `tempfile.mkdtemp()` fallback returns a NEW dir each call -> child writes to A, import reads B
  -> `Saved 1398 flights -> ...` then `Saved 0 flights`, returncode 0, run looks healthy.
- Fix: `_fallback_scratch_dir()` = `<tmpdir>/skybreak-scratch-<uid>` (0700), stable across calls
  and restarts. Also stops the 60+ orphan `/tmp/skybreak-scratch-*` dirs per run.
- TESTING GOTCHA: on a dev host `/tmp/skybreak-scratch` exists and IS writable, so the fallback
  is unreachable — stub `_is_writable` to force it. `TMPDIR` does NOT work: `gettempdir()` caches.
- Suite 370 passed / 2 skipped, both CI jobs green, squash-merged.
- STILL OPEN (ops): live container runs the pre-#115 image; rebuild + restart + scrape needed.


# Price fetch: Google consent/sgsync interstitial (2026-12-30, PR #116 `75f6692`)
- "Kein Preis in der Trip-Suche" + Log `Keine Flugdaten in der Antwort (script ds:1 fehlt)`
  preceded by a `primp` line for `https://www.google.com/sgsync?...` = Google sent an
  INTERSTITIAL (consent redirect or "Verifying..." page), HTTP 200, no `ds:1` script.
  Old code read that as "flight not listed" and returned nulls.
- Only the long `CAESHAgBEh...` SOCS cookie works; the `CAAaBgiAk9HZBg` one the consent flow
  sets is NOT sufficient. A container without a seeded cookie still fails — now loudly.
- `trip_price_quotes` caches 1 h: a failed quote stays `cached: True` with nulls until the row
  is deleted or the hour passes.
- Details: .openhands/memory/2026-12-30.md
