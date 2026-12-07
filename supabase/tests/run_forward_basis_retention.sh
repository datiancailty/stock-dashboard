#!/bin/sh
# Run as a non-root user with PostgreSQL server binaries on PATH.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
tmp=$(mktemp -d /tmp/forward-retention.XXXXXXXX)
cleanup() {
  if [ -f "$tmp/data/postmaster.pid" ]; then pg_ctl -D "$tmp/data" -m immediate -w stop; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
initdb -D "$tmp/data" -A trust -U postgres --no-locale >/dev/null
pg_ctl -D "$tmp/data" -l "$tmp/server.log" -o "-k $tmp -c listen_addresses=''" -w start
psql -X -h "$tmp" -U postgres -d postgres -v ON_ERROR_STOP=1 -f "$here/forward_basis_retention.sql"
