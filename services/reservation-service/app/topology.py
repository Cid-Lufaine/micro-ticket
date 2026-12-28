"""Debe coincidir con deploy/platform/rabbitmq/definitions.json (lo comprueba una prueba)."""
QUEUE = "reservation-service.events"
TYPES = ("event.published", "event.status_changed", "event.prices_changed", "friendship.created",
         "friendship.removed", "admission.granted", "admission.ended", "payment.completed")
