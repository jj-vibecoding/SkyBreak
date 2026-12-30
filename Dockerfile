# Builder: Python + Node für Build + DB-Init
FROM python:3.11-slim AS builder
RUN apt-get update && apt-get install -y --no-install-recommends gcc libsqlite3-dev nodejs npm && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY skybreak/ ./skybreak/
COPY frontend/ ./frontend/
RUN cd frontend && npm ci --no-audit --no-fund && npm run build

# Final: nur Runtime
FROM python:3.11-slim
WORKDIR /app
# libsqlite3-0 is the only native runtime dep (Python's sqlite3 binds to it).
# No GTK/Chromium/Playwright libs are needed at runtime: they were only ever used
# by tests; the price scraper uses primp+selectolax (pure HTTP).
RUN apt-get update && apt-get install -y --no-install-recommends libsqlite3-0 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /app/requirements.txt .
COPY --from=builder /app/skybreak/ ./skybreak/
COPY --from=builder /app/frontend/build ./frontend/build

EXPOSE 8080
ENV PYTHONUNBUFFERED=1
ENV DB_FILE=/data/skybreak.db FRONTEND_BUILD_DIR=/app/frontend/build

# Identity the container runs as. Docker's USER directive is resolved at build
# time and cannot read an environment variable, so these are applied at runtime
# by docker/entrypoint.sh. The build-time user below only exists so the default
# id has a name and /data gets a sane owner.
ENV PUID=1001
ENV PGID=1001

# /data holds the SQLite database, so it has to be writable by that user; the
# volume is chowned here and Docker applies the ownership to a fresh mount too.
# /tmp is where the scraper keeps its intermediate <IATA>_direct.json files
# (see SKYBREAK_TMP_DIR in skybreak/scraper_job.py); it must be writable by the
# unprivileged runtime user, so it cannot stay root-owned 1777 from the base image.
RUN groupadd --system --gid "$PGID" skybreak \
    && useradd --system --uid "$PUID" --gid skybreak --home-dir /app --no-create-home skybreak \
    && mkdir -p /data /tmp/skybreak-scratch \
    && chown -R skybreak:skybreak /data /app /tmp/skybreak-scratch \
    && chmod 1777 /tmp

# Scratch directory for the flight scraper. Points at a path inside the image
# that the runtime user owns; override it if /data is the only writable mount.
ENV SKYBREAK_TMP_DIR=/tmp/skybreak-scratch

# A non-root process cannot bind port 80, so the app listens on 8080 and the
# container publishes it as 8088:8080 (see README and docker-compose example).
ENV PORT=8080

# Drops root to PUID:PGID and then execs CMD. Set PUID/PGID to match the host
# owner of the /data mount (see README).
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

# Liveness probe against the health endpoint. python:3.11-slim ships no curl,
# so the check uses the stdlib instead of adding a package.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8080'), timeout=4).status == 200 else 1)"]

# DB schema is created/migrated at container startup, not at build time.
CMD ["python", "-m", "skybreak.app"]
