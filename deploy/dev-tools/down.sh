#!/usr/bin/env bash
# Stops the development database viewer. The databases are not touched.
set -euo pipefail
cd "$(dirname "$0")/../.."
docker compose --progress quiet --env-file .env -f deploy/dev-tools/compose.yaml down
echo "Database viewer stopped."
