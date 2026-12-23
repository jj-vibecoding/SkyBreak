#!/bin/sh
# Run the app as the uid/gid configured via PUID/PGID.
#
# Docker's USER directive is resolved at build time, so it cannot read an
# environment variable. The unprivileged identity therefore has to be applied
# here, at container start, before the app is exec'd.
#
# The ids matter because /data is usually a bind mount owned by the host: the
# process has to run as an id that may write to it, or every SQLite write fails.
set -e

PUID="${PUID:-1001}"
PGID="${PGID:-1001}"

if [ "$(id -u)" -eq 0 ]; then
    # --clear-groups drops the supplementary groups of the build-time user and
    # --inh-caps=-all removes the inherited capabilities, so the drop is not
    # cosmetic: the process really loses root.
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups --inh-caps=-all -- "$@"
fi

# Already started unprivileged (e.g. compose `user:` or `docker run --user`).
# setpriv would fail here, so exec the command as-is.
exec "$@"