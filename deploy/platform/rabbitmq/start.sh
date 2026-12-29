#!/bin/sh
# With load_definitions RabbitMQ does not create the default user: it is generated here from the environment,
# so that no credentials are versioned. Then the image's normal start goes on.
set -eu
: "${BROKER_USER:?}" "${BROKER_PASSWORD:?}"
dir=/etc/rabbitmq/definitions.d
mkdir -p "$dir"
cp /topology/definitions.json "$dir/10-topology.json"
umask 077
cat > "$dir/00-user.json" <<JSON
{"vhosts": [{"name": "/"}],
 "users": [{"name": "$BROKER_USER", "password": "$BROKER_PASSWORD", "tags": ["administrator"]}],
 "permissions": [{"user": "$BROKER_USER", "vhost": "/", "configure": ".*", "write": ".*", "read": ".*"}]}
JSON
chown -R rabbitmq:rabbitmq "$dir"
exec docker-entrypoint.sh rabbitmq-server
