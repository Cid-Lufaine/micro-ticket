"""Límites por clave con ventana deslizante, en memoria (auth-service tiene una instancia, tabla 2.4)."""
import math
import time
from collections import defaultdict, deque

from ticketguard_common.errors import ProblemError

from . import metrics


class Window:
    def __init__(self, operation: str, limit: int, window_sec: float):
        self.operation, self.limit, self.window = operation, limit, window_sec
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def _trim(self, key: str, now: float) -> deque[float]:
        hits = self.hits.get(key)
        if hits is None:
            return deque()
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if not hits:
            del self.hits[key]  # no acumular claves vacías
        return hits

    def check(self, key: str) -> None:
        """429 si la clave ya llegó al límite; no registra nada."""
        now = time.monotonic()
        hits = self._trim(key, now)
        if len(hits) >= self.limit:
            metrics.LIMITED.labels(self.operation).inc()
            retry = max(1, math.ceil(hits[0] + self.window - now))
            raise ProblemError(429, "too_many_requests", "Too many requests",
                               "Too many attempts; try again later.", retry_after=retry)

    def add(self, key: str) -> None:
        self.hits[key].append(time.monotonic())

    def hit(self, key: str) -> None:
        self.check(key)
        self.add(key)

    def clear(self, key: str) -> None:
        self.hits.pop(key, None)
