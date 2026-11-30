"""Fan-out de l'outbox, envoi signe, relances (backoff exponentiel + jitter), dead letter, replay.

Politique (ADR 0005) : 8 tentatives au total. Delai avant la tentative n+1 :
    15 s * 4^(n-1)  ->  15 s, 1 min, 4 min, 16 min, ~1 h 04, ~4 h 16, ~17 h 04  (somme ~ 22,9 h)
avec un jitter de +/- 20 % pour eviter les rafales synchronisees. Apres la 8e tentative
echouee, la livraison passe en `dead` ; POST /v1/webhook-events/{id}/replay la relance.
"""

import hashlib
import hmac
import json
import random
import time
from collections.abc import Callable
from typing import Any

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from xaalis.core.config import get_settings
from xaalis.core.logging import request_id_var
from xaalis.webhooks.ssrf import validate_webhook_url

log = structlog.get_logger()

MAX_ATTEMPTS = 8
BASE_DELAY_SECONDS = 15
BACKOFF_FACTOR = 4
JITTER = 20  # pour cent

_http: httpx.AsyncClient | None = None


def get_http() -> httpx.AsyncClient:
    global _http
    if _http is None:
        timeout = get_settings().webhook_timeout_seconds
        _http = httpx.AsyncClient(timeout=httpx.Timeout(timeout), follow_redirects=False)
    return _http


def set_http(client: httpx.AsyncClient | None) -> None:
    global _http
    _http = client


def backoff_delay(attempts_done: int, rng: Callable[[], int] | None = None) -> int:
    """Delai (secondes) avant la tentative suivante, apres `attempts_done` echecs (1..7)."""
    base = BASE_DELAY_SECONDS * BACKOFF_FACTOR ** (attempts_done - 1)
    jitter_pct = (rng or (lambda: random.randint(-JITTER, JITTER)))()  # noqa: S311
    return int(max(1, base * (100 + jitter_pct) // 100))


def sign_payload(secret: str, body: str, timestamp: int) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


async def fan_out(session: AsyncSession, limit: int = 100) -> int:
    """Outbox -> livraisons : cree une livraison par endpoint abonne (rejoue = remet a zero)."""
    events = (
        await session.execute(
            text(
                "SELECT id, merchant_id, livemode, type FROM webhook_events "
                "WHERE NOT fanned_out ORDER BY created_at LIMIT :n FOR UPDATE SKIP LOCKED"
            ),
            {"n": limit},
        )
    ).all()
    for event in events:
        await session.execute(
            text(
                "INSERT INTO webhook_deliveries (event_id, endpoint_id) "
                "SELECT :e, id FROM webhook_endpoints "
                "WHERE merchant_id = :m AND livemode = :l AND enabled "
                "AND (cardinality(events) = 0 OR :t = ANY(events)) "
                "ON CONFLICT (event_id, endpoint_id) DO UPDATE SET status = 'pending', "
                "attempts = 0, next_attempt_at = now(), last_error = NULL, "
                "last_status_code = NULL, delivered_at = NULL"
            ),
            {"e": event.id, "m": event.merchant_id, "l": event.livemode, "t": event.type},
        )
        await session.execute(
            text("UPDATE webhook_events SET fanned_out = true WHERE id = :id"), {"id": event.id}
        )
    return len(events)


async def _send(delivery: Any) -> tuple[int | None, str | None]:
    """Un envoi HTTP signe. Retourne (code HTTP, erreur)."""
    body = json.dumps(delivery.payload, separators=(",", ":"), sort_keys=True)
    timestamp = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Xaalis-Webhooks/1.0",
        "X-Xaalis-Signature": sign_payload(delivery.secret, body, timestamp),
        "X-Xaalis-Event-Id": delivery.event_id,
        "X-Xaalis-Delivery-Attempt": str(delivery.attempts + 1),
    }
    request_id = delivery.request_id or request_id_var.get()
    if request_id:
        headers["X-Request-Id"] = request_id
    try:
        await validate_webhook_url(delivery.url, livemode=delivery.livemode)  # SSRF a l'envoi
        response = await get_http().post(delivery.url, content=body, headers=headers)
    except Exception as exc:
        return None, type(exc).__name__ if not str(exc) else f"{type(exc).__name__}: {exc}"[:200]
    if 200 <= response.status_code < 300:
        return response.status_code, None
    return response.status_code, f"HTTP {response.status_code}"


async def deliver_due(
    sessionmaker: async_sessionmaker[AsyncSession], limit: int = 50
) -> dict[str, int]:
    """Traite les livraisons echues, une transaction par livraison (FOR UPDATE SKIP LOCKED)."""
    stats = {"delivered": 0, "retry": 0, "dead": 0}
    for _ in range(limit):
        async with sessionmaker() as session, session.begin():
            delivery = (
                await session.execute(
                    text(
                        "SELECT d.id, d.event_id, d.attempts, e.payload, e.livemode, e.request_id, "
                        "w.url, w.secret FROM webhook_deliveries d "
                        "JOIN webhook_events e ON e.id = d.event_id "
                        "JOIN webhook_endpoints w ON w.id = d.endpoint_id "
                        "WHERE d.status = 'pending' AND d.next_attempt_at <= now() "
                        "ORDER BY d.next_attempt_at LIMIT 1 FOR UPDATE OF d SKIP LOCKED"
                    )
                )
            ).first()
            if delivery is None:
                return stats
            code, error = await _send(delivery)
            attempts = delivery.attempts + 1
            if error is None:
                await session.execute(
                    text(
                        "UPDATE webhook_deliveries SET status = 'delivered', attempts = :a, "
                        "last_status_code = :c, last_error = NULL, delivered_at = now() "
                        "WHERE id = :id"
                    ),
                    {"a": attempts, "c": code, "id": delivery.id},
                )
                stats["delivered"] += 1
            elif attempts >= MAX_ATTEMPTS:
                await session.execute(
                    text(
                        "UPDATE webhook_deliveries SET status = 'dead', attempts = :a, "
                        "last_status_code = :c, last_error = :e WHERE id = :id"
                    ),
                    {"a": attempts, "c": code, "e": error, "id": delivery.id},
                )
                stats["dead"] += 1
                log.warning("webhook.dead_letter", event_id=delivery.event_id, attempts=attempts)
            else:
                await session.execute(
                    text(
                        "UPDATE webhook_deliveries SET attempts = :a, last_status_code = :c, "
                        "last_error = :e, "
                        "next_attempt_at = now() + CAST(:d AS integer) * interval '1 second' "
                        "WHERE id = :id"
                    ),
                    {
                        "a": attempts,
                        "c": code,
                        "e": error,
                        "d": backoff_delay(attempts),
                        "id": delivery.id,
                    },
                )
                stats["retry"] += 1
    return stats


async def replay_event(
    session: AsyncSession, merchant_id: str, livemode: bool, event_id: str
) -> bool:
    """Remet l'evenement dans l'outbox (meme depuis la dead letter). False si introuvable."""
    updated = await session.execute(
        text(
            "UPDATE webhook_events SET fanned_out = false "
            "WHERE id = :id AND merchant_id = :m AND livemode = :l RETURNING id"
        ),
        {"id": event_id, "m": merchant_id, "l": livemode},
    )
    return updated.first() is not None
