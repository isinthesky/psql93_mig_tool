#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source_bin=${PG_SOURCE_BIN:-$(pg_config --bindir)}
target_bin=${PG_TARGET_BIN:-$(pg_config --bindir)}
root=$(mktemp -d /tmp/dbmt-postgres.XXXXXXXX)
cleanup() {
  for pair in "$source_bin:source" "$target_bin:target"; do
    if [[ -f "$root/${pair##*:}/postmaster.pid" ]]; then
      "${pair%:*}/pg_ctl" -D "$root/${pair##*:}" -m immediate -w stop || return 1
    fi
  done
  rm -rf -- "$root"
}
trap cleanup EXIT

export DBMT_TEST_PASSWORD
DBMT_TEST_PASSWORD=$(openssl rand -hex 32)
printf '%s\n' "$DBMT_TEST_PASSWORD" > "$root/password"
export DBMT_TEST_SOURCE_PORT=$((18000 + RANDOM % 10000))
export DBMT_TEST_TARGET_PORT=$((30000 + RANDOM % 10000))

start_cluster() {
  local bin=$1 data=$root/$2 port=$3
  shift 3
  "$bin/initdb" -N -U dbmt --locale=C --encoding=UTF8 --auth-local=trust --auth-host=md5 --pwfile="$root/password" -D "$data" > /dev/null
  "$bin/pg_ctl" -D "$data" -l "$data/server.log" -o "-k $root -h 127.0.0.1 -p $port" -w start || { cat "$data/server.log" >&2; return 1; }
  for name in "$@"; do
    "$bin/createdb" -h "$root" -p "$port" -U dbmt "$name"
  done
  "$bin/psql" -X -h "$root" -p "$port" -U dbmt postgres -Atc 'SHOW server_version'
}

start_cluster "$source_bin" source "$DBMT_TEST_SOURCE_PORT" dbmt_source
start_cluster "$target_bin" target "$DBMT_TEST_TARGET_PORT" dbmt_target dbmt_restore dbmt_schema
"$source_bin/psql" -X -h "$root" -p "$DBMT_TEST_SOURCE_PORT" -U dbmt dbmt_source -v ON_ERROR_STOP=1 -f fixtures/source.sql
"$1" "$root/data"
for db in dbmt_target dbmt_restore; do
  query=("$target_bin/psql" -X -h "$root" -p "$DBMT_TEST_TARGET_PORT" -U dbmt "$db" -At -v ON_ERROR_STOP=1)
  test "$("${query[@]}" -c 'SELECT count(*) FROM partition_table_info')" = 5
  test "$("${query[@]}" -c 'SELECT count(*) FROM point_history')" = 2
  test "$("${query[@]}" -c "SELECT changed_value FROM point_history WHERE path_id=1")" = $'한글,\n"quoted"'
  "${query[@]}" -c "INSERT INTO point_history VALUES(3,1704034800002,'route',true)"
  test "$("${query[@]}" -c 'SELECT count(*) FROM ONLY point_history_240101')" = 3
done
