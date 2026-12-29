# Sourced by the scripts that need tokens of invented users (load tests, stubs): exports the signing key of
# auth-service, read from its database with this machine's access to Docker. The services have no way to give it.
# shellcheck shell=bash
TOKEN_SIGNING_KEY=$(MSYS_NO_PATHCONV=1 docker compose --env-file .env -f deploy/platform/compose.yaml exec -T auth-db \
  sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<<"SELECT kid || ':' ||
  translate(encode(convert_to(private_pem, 'UTF8'), 'base64'), E'\\n', '') FROM signing_keys ORDER BY created_at DESC LIMIT 1")
[ -n "$TOKEN_SIGNING_KEY" ] || { echo "auth-service has no signing key yet: start the platform first" >&2; exit 1; }
export TOKEN_SIGNING_KEY
