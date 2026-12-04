#!/bin/sh
# Make sure the SQLite volume is writable, then run the app as the unprivileged appuser.
set -e
if [ "$(id -u)" = "0" ]; then
  chown -R appuser /app/data/sqlite
  exec setpriv --reuid=appuser --regid=appuser --init-groups "$@"
fi
exec "$@"
