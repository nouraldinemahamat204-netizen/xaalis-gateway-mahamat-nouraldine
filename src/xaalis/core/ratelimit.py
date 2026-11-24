"""Limiteur de debit a fenetre fixe d'une minute (XG-13).

Redis (INCR + EXPIRE) est utilise quand REDIS_URL est defini ; en cas de panne Redis, ou si
REDIS_URL est vide (tests), on bascule sur un compteur en memoire du processus : le service
reste disponible (fail-open) plutot que de refuser tout le trafic.
"""

import time
from typing import Any

import structlog

from xaalis.core.config import get_settings
from xaalis.core.errors import ProblemError

log = structlog.get_logger()

WINDOW_SECONDS = 60


class RateLimiter:
    def __init__(self) -> None:
        self._redis: Any = None
        self._redis_url: str | None = None
        self._memory: dict[str, int] = {}

    def _client(self) -> Any:
        url = get_settings().redis_url
        if not url:
            return None
        if self._redis is None or self._redis_url != url:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(url, socket_timeout=0.25, socket_connect_timeout=0.25)
            self._redis_url = url
        return self._redis

    async def _incr(self, key: str) -> int:
        client = self._client()
        if client is not None:
            try:
                pipe = client.pipeline()
                pipe.incr(key)
                pipe.expire(key, WINDOW_SECONDS + 5)
                count, _ = await pipe.execute()
                return int(count)
            except Exception as exc:
                log.warning("ratelimit.redis_unavailable", error=type(exc).__name__)
        if len(self._memory) > 50_000:
            self._memory.clear()
        self._memory[key] = self._memory.get(key, 0) + 1
        return self._memory[key]

    async def hit(self, bucket: str, limit: int) -> tuple[bool, int]:
        """Retourne (autorise, secondes avant la prochaine fenetre)."""
        now = int(time.time())
        retry_after = WINDOW_SECONDS - now % WINDOW_SECONDS
        count = await self._incr(f"rl:{bucket}:{now // WINDOW_SECONDS}")
        return count <= limit, retry_after

    def reset(self) -> None:
        self._memory.clear()


_limiter = RateLimiter()


def get_limiter() -> RateLimiter:
    return _limiter


async def enforce_rate_limit(bucket: str, limit: int) -> None:
    allowed, retry_after = await _limiter.hit(bucket, limit)
    if not allowed:
        raise ProblemError(
            429,
            "rate_limited",
            "Too many requests",
            "Limite de debit depassee.",
            headers={"Retry-After": str(retry_after)},
        )
