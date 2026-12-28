#!/usr/bin/env bash
# Backs up the five PostgreSQL databases with pg_dump while the platform keeps running (SAD 4.3).
# Usage: bash deploy/backup.sh          prints the folder created, backups/<UTC date> by default
#   BACKUP_DIR=/mnt/external   another place: a copy on the same disk does not survive losing the host
#   BACKUP_KEEP=7              backups kept; older ones made by this script are deleted
# The files hold accounts and the token signing key: keep them private. They are not encrypted.
# Not included: Redis and RabbitMQ (deploy/restore.sh rebuilds what it can) and .env.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
source deploy/databases.sh
root="${BACKUP_DIR:-backups}" keep="${BACKUP_KEEP:-7}"
[[ "$keep" =~ ^[1-9][0-9]*$ ]] || { echo "BACKUP_KEEP must be a number from 1" >&2; exit 2; }
name=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$root"
tmp="$root/.$name.partial" # takes its final name only when complete
mkdir "$tmp"
trap 'rm -rf "$tmp"' EXIT

pids=()
for entry in "${DATABASES[@]}"; do
  read -r stack service db <<<"$entry"
  compose "$stack" exec -T "$service" sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' \
    >"$tmp/$db.dump" </dev/null &
  pids+=($!)
done
wait_all "${pids[@]}" || { echo "Backup failed: nothing was kept" >&2; exit 1; }
# The seeder needs it to recognise the demo data.
[ ! -f scripts/out/demo/demo.json ] || cp scripts/out/demo/demo.json "$tmp/"
(cd "$tmp" && sha256sum -- * >SHA256SUMS)
mv "$tmp" "$root/$name"

made=() # oldest first; anything else in the folder is left alone
for path in "$root"/*; do
  [[ "${path##*/}" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] && [ -f "$path/SHA256SUMS" ] && made+=("$path")
done
for ((i = 0; i < ${#made[@]} - keep; i++)); do rm -rf "${made[$i]:?}"; done
echo "$root/$name"
