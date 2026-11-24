"""Metriques Prometheus. Les gauges d'etat (intents, file de webhooks, ecarts) sont calculees
depuis la base au moment du scrape, donc exactes meme si plusieurs processus ecrivent."""

from prometheus_client import Gauge, Histogram
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.payments.breaker import OPERATORS, BreakerState, get_breaker

REQUEST_LATENCY = Histogram(
    "xaalis_http_request_duration_seconds",
    "Latence des requetes HTTP par route",
    ["method", "route", "status"],
)
INTENTS = Gauge("xaalis_payment_intents", "Intents par statut et operateur", ["status", "operator"])
BREAKER_OPEN = Gauge("xaalis_circuit_breaker_open", "1 si le disjoncteur est ouvert", ["operator"])
BREAKER_STATE = Gauge(
    "xaalis_circuit_breaker_state", "Etat (0 ferme, 1 semi-ouvert, 2 ouvert)", ["operator"]
)
WEBHOOK_QUEUE = Gauge("xaalis_webhook_queue_depth", "Livraisons de webhooks en attente")
WEBHOOK_DEAD = Gauge("xaalis_webhook_dead_letters", "Livraisons en dead letter")
RECON_DISCREPANCIES = Gauge(
    "xaalis_reconciliation_discrepancies", "Ecarts de rapprochement par type", ["kind"]
)

_STATE_VALUE = {BreakerState.CLOSED: 0, BreakerState.HALF_OPEN: 1, BreakerState.OPEN: 2}


async def refresh_gauges(session: AsyncSession) -> None:
    for operator in OPERATORS:
        state = get_breaker(operator).state
        BREAKER_STATE.labels(operator).set(_STATE_VALUE[state])
        BREAKER_OPEN.labels(operator).set(1 if state is BreakerState.OPEN else 0)

    INTENTS.clear()
    rows = await session.execute(
        text(
            "SELECT status, COALESCE(operator, 'none') AS operator, count(*) AS n "
            "FROM payment_intents GROUP BY 1, 2"
        )
    )
    for row in rows:
        INTENTS.labels(row.status, row.operator).set(row.n)

    queue = await session.execute(
        text(
            "SELECT count(*) FILTER (WHERE status = 'pending') AS pending, "
            "count(*) FILTER (WHERE status = 'dead') AS dead FROM webhook_deliveries"
        )
    )
    counts = queue.one()
    WEBHOOK_QUEUE.set(counts.pending)
    WEBHOOK_DEAD.set(counts.dead)

    RECON_DISCREPANCIES.clear()
    rows = await session.execute(
        text("SELECT kind, count(*) AS n FROM reconciliation_discrepancies GROUP BY 1")
    )
    for row in rows:
        RECON_DISCREPANCIES.labels(row.kind).set(row.n)
