"""Debe coincidir con deploy/platform/rabbitmq/definitions.json (lo comprueba una prueba)."""
QUEUE = "queue-service.events"
TYPES = ("event.published", "event.status_changed", "hold.created", "hold.closed",
         "friendship.created", "friendship.removed", "ticket.issued")
