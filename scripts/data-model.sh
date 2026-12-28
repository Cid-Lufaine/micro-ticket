#!/usr/bin/env bash
# Regenerates docs/data-model.md from the live schema of every service database (both stacks must be running).
# Run it after adding a migration. Usage: bash scripts/data-model.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
out=scripts/out/schema
mkdir -p "$out"
# One JSON document per database: columns, primary keys, unique constraints and foreign keys of schema public.
query=$(cat <<'SQL'
SELECT json_build_object(
  'columns', (SELECT json_agg(json_build_object('t', c.relname, 'c', a.attname,
                     'type', format_type(a.atttypid, a.atttypmod), 'null', NOT a.attnotnull)
                     ORDER BY c.relname, a.attnum)
              FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
                AND a.attnum > 0 AND NOT a.attisdropped),
  'constraints', (SELECT json_agg(json_build_object('t', c.relname, 'kind', k.contype,
                     'cols', (SELECT json_agg(attname ORDER BY array_position(k.conkey, attnum))
                              FROM pg_attribute WHERE attrelid = k.conrelid AND attnum = ANY (k.conkey)),
                     'ref', f.relname,
                     'refcols', (SELECT json_agg(attname ORDER BY array_position(k.confkey, attnum))
                                 FROM pg_attribute WHERE attrelid = k.confrelid AND attnum = ANY (k.confkey)))
                     ORDER BY c.relname, k.conname)
                  FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
                  JOIN pg_namespace n ON n.oid = c.relnamespace LEFT JOIN pg_class f ON f.oid = k.confrelid
                  WHERE n.nspname = 'public' AND k.contype IN ('p', 'u', 'f') AND NOT c.relispartition))
SQL
)
for target in platform:auth platform:catalog platform:profile platform:payment event:reservation; do
  stack=${target%%:*} db=${target#*:}
  docker exec -i "ticketguard-$stack-$db-db-1" sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAq' \
    <<<"$query" > "$out/$db.json"
done
docker run --rm -v "$PWD:/w" -w /w ticketguard/tools:0.1.0 python -I scripts/data_model.py "$out" docs/data-model.md
echo "docs/data-model.md regenerated."
