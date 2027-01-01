#!/usr/bin/env bash
# Restores a backup made by deploy/backup.sh.
# Usage: bash deploy/restore.sh --check <folder>   only tests the backup, in a temporary PostgreSQL
#        bash deploy/restore.sh <folder> [-y]      REPLACES all the data of both stacks and starts them
# Works on a running platform and on a new machine (after creating .env). What is not in PostgreSQL:
#   - the virtual queue is emptied; events, friendships and tickets sold or cancelled reach it again from the outboxes, but
#     buyers who were waiting or had an admission pass must join again;
#   - messages that were travelling through RabbitMQ at the time of the backup are lost.
set -euo pipefail
cd "$(dirname "$0")/.."
source deploy/databases.sh
usage() { sed -n 2,5p "$0" >&2; exit 2; }
check=no yes=no dir=""
for arg in "$@"; do
  case "$arg" in
    --check) check=yes ;;
    -y) yes=yes ;;
    -*) usage ;;
    *) [ -z "$dir" ] || usage; dir="$arg" ;;
  esac
done
[ -n "$dir" ] && [ -f "$dir/SHA256SUMS" ] || usage
(cd "$dir" && sha256sum --quiet -c SHA256SUMS) || { echo "The backup is damaged" >&2; exit 1; }
for entry in "${DATABASES[@]}"; do
  read -r _ _ db <<<"$entry"
  [ -s "$dir/$db.dump" ] || { echo "The backup has no $db.dump" >&2; exit 1; }
done

if [ "$check" = yes ]; then
  image=$(grep -m1 -oE 'postgres:16[^ ]*' deploy/event/compose.yaml | tr -d '\r')
  box=$(docker run -d --rm --network none -e POSTGRES_PASSWORD=check "$image")
  trap 'docker rm -f "$box" >/dev/null' EXIT
  for _ in $(seq 60); do # -h: the image's first start listens only on its socket
    docker exec "$box" pg_isready -q -h 127.0.0.1 -U postgres && break
    sleep 0.5
  done
  rows() { grep -vE '^\\(un)?restrict |^-- ' | LC_ALL=C sort; } # the order of the tables may change
  for entry in "${DATABASES[@]}"; do
    read -r _ _ db <<<"$entry"
    docker exec "$box" createdb -U postgres "$db"
    docker exec -i "$box" pg_restore -U postgres --no-owner --no-acl --exit-on-error -d "$db" <"$dir/$db.dump"
    # Its rows, dumped again, must be the same as in the backup (the schema is not compared: PostgreSQL
    # rewrites some CHECK expressions; --exit-on-error already makes sure that all of it was created).
    a=$(docker exec -i "$box" pg_restore --data-only -f - <"$dir/$db.dump" | rows | sha256sum)
    b=$(docker exec "$box" pg_dump -U postgres --data-only "$db" 2>/dev/null | rows | sha256sum)
    [ "$a" = "$b" ] || { echo "FAIL $db: the restored data differs from the backup" >&2; exit 1; }
    echo "OK  $db: restored and identical"
  done
  exit 0
fi

if [ "$yes" != yes ]; then
  read -r -p "All current accounts, purchases and events will be replaced by $dir. Continue? [y/N] " answer
  [ "$answer" = y ] || [ "$answer" = Y ] || exit 0
fi
docker network inspect ticketguard-link >/dev/null 2>&1 || docker network create ticketguard-link >/dev/null
compose platform stop auth-service catalog-service profile-service payment-service queue-service
compose event stop reservation-service reservation-worker
compose platform up -d --wait --wait-timeout 120 auth-db catalog-db profile-db payment-db redis-queue
compose event up -d --wait --wait-timeout 120 reservation-db

# First everything into <database>_restore: a failure here leaves the current data as it was.
load() { # stack service database
  compose "$1" exec -T "$2" sh -ec 'dropdb -U "$POSTGRES_USER" --if-exists --force "${POSTGRES_DB}_restore"
    createdb -U "$POSTGRES_USER" "${POSTGRES_DB}_restore"
    exec pg_restore -U "$POSTGRES_USER" --no-owner --no-acl --exit-on-error -d "${POSTGRES_DB}_restore"' \
    <"$dir/$3.dump"
  # Sent again so that queue-service, whose data is in Redis, learns them. The others ignore repeated messages.
  compose "$1" exec -T "$2" sh -ec 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "${POSTGRES_DB}_restore" -c "
    UPDATE outbox SET published_at = NULL WHERE type IN (
      '\''event.published'\'', '\''event.status_changed'\'', '\''friendship.created'\'', '\''friendship.removed'\'',
      '\''ticket.issued'\'', '\''ticket.cancelled'\'')"' </dev/null
}
pids=()
for entry in "${DATABASES[@]}"; do
  read -r stack service db <<<"$entry"
  load "$stack" "$service" "$db" &
  pids+=($!)
done
wait_all "${pids[@]}" || { echo "Restore failed: the current data was not changed. Start it with deploy/up.sh" >&2; exit 1; }

for entry in "${DATABASES[@]}"; do
  read -r stack service _ <<<"$entry"
  compose "$stack" exec -T "$service" sh -ec 'dropdb -U "$POSTGRES_USER" --if-exists --force "$POSTGRES_DB"
    psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
      -c "ALTER DATABASE \"${POSTGRES_DB}_restore\" RENAME TO \"$POSTGRES_DB\""' </dev/null
done
compose platform exec -T redis-queue redis-cli FLUSHALL </dev/null >/dev/null
if [ -f "$dir/demo.json" ]; then
  mkdir -p scripts/out/demo
  cp "$dir/demo.json" scripts/out/demo/demo.json
fi
bash deploy/up.sh
echo "Restored from $dir"
