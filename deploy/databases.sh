# Sourced by backup.sh and restore.sh: the databases of both stacks, as "stack service database".
# shellcheck shell=bash disable=SC2034
DATABASES=("platform auth-db auth" "platform catalog-db catalog" "platform profile-db profile"
  "platform payment-db payment" "event reservation-db reservation")
export MSYS_NO_PATHCONV=1
compose() { # stack, arguments...
  local stack="$1"
  shift
  docker compose --progress quiet --env-file .env -f "deploy/$stack/compose.yaml" "$@"
}
wait_all() { # pids: fails if any of them failed
  local pid bad=0
  for pid in "$@"; do wait "$pid" || bad=1; done
  return "$bad"
}
