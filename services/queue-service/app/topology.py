"""Must match deploy/platform/rabbitmq/definitions.json (a test checks it)."""
QUEUE = "queue-service.events"
TYPES = ("event.published", "event.status_changed", "hold.created", "hold.closed",
         "friendship.created", "friendship.removed", "ticket.issued", "ticket.cancelled", "event.sold_out")
