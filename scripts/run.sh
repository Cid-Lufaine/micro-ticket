#!/usr/bin/env bash
# Usage: bash scripts/run.sh <seed|seeder|seed-users|catalog|profile|token|test|psp|demo|verify-h1|verify-h2|verify-h3> [arguments]
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 # Git Bash: do not convert the paths of the container

case "${1:-}" in
  seed) cmd=(python seed.py) ;;
  catalog) cmd=(python catalog.py) ;;
  profile) cmd=(python profile_stub.py) ;;
  token) cmd=(python token_stub.py) ;;
  seeder) cmd=(python seeder.py) ;;
  seed-users) cmd=(python seed_users.py) ;;
  psp) cmd=(python psp.py) ;;
  demo) cmd=(python demo_queue.py) ;;
  verify-h1) cmd=(python verify_h1.py) ;;
  verify-h2) cmd=(python verify_h2.py) ;;
  verify-h3) cmd=(python verify_h3.py) ;;
  test) cmd=(python -m pytest -q -p no:cacheprovider -o asyncio_mode=auto tests) ;;
  *) echo "Usage: $0 <seed|seeder|seed-users|catalog|profile|token|test|psp|demo|verify-h1|verify-h2|verify-h3> [arguments]" >&2; exit 2 ;;
esac
shift
source scripts/signing-key.sh
compose=(docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml --profile tools)
"${compose[@]}" build -q tools >&2
exec "${compose[@]}" run --rm -T --no-deps tools "${cmd[@]}" "$@"
