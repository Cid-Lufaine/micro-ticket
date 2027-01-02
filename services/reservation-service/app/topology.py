"""Must match deploy/platform/rabbitmq/definitions.json (a test checks it)."""
QUEUE = "reservation-service.events"
TYPES = ("event.published", "event.status_changed", "event.prices_changed", "friendship.created",
         "friendship.removed", "admission.granted", "admission.ended", "payment.completed",
         "user.identity_changed")
