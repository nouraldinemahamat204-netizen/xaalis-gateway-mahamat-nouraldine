"""Disjoncteur par operateur : ferme -> ouvert apres 5 echecs consecutifs -> semi-ouvert apres 30 s.

L'etat est en memoire du processus (un seul processus uvicorn dans le compose) : voir ADR 0004.
"""

import time
from collections.abc import Callable
from enum import StrEnum

FAILURE_THRESHOLD = 5
RESET_TIMEOUT_SECONDS = 30.0


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = FAILURE_THRESHOLD,
        reset_timeout: float = RESET_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._timeout = reset_timeout
        self._clock = clock
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False

    @property
    def state(self) -> BreakerState:
        if self._state is BreakerState.OPEN and self._clock() - self._opened_at >= self._timeout:
            self._state = BreakerState.HALF_OPEN
            self._probe_in_flight = False
        return self._state

    def allow(self) -> bool:
        """Autorise-t-on un appel ? En semi-ouvert, un seul appel d'essai a la fois."""
        state = self.state
        if state is BreakerState.CLOSED:
            return True
        if state is BreakerState.OPEN or self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._probe_in_flight = False

    def record_failure(self) -> None:
        state = self.state
        self._failures += 1
        self._probe_in_flight = False
        if state is BreakerState.HALF_OPEN or self._failures >= self._threshold:
            self._state = BreakerState.OPEN
            self._opened_at = self._clock()


OPERATORS = ("gopay", "teranga", "ndiaga")
_breakers: dict[str, CircuitBreaker] = {name: CircuitBreaker() for name in OPERATORS}


def get_breaker(operator: str) -> CircuitBreaker:
    return _breakers[operator]


def reset_breakers() -> None:
    for name in OPERATORS:
        _breakers[name] = CircuitBreaker()
