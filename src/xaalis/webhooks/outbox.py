"""Ecriture de l'outbox : un evenement par changement d'etat, DANS la transaction metier.

Si la transaction est annulee (rollback), la ligne disparait avec elle : un webhook ne peut donc
jamais partir pour un paiement qui n'a pas ete valide.
"""

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.ids import new_id
from xaalis.core.logging import request_id_var

EVENT_TYPES = (
    "payment.succeeded",
    "payment.failed",
    "payment.canceled",
    "payment.expired",
    "refund.succeeded",
    "payout.paid",
)


async def emit_event(
    session: AsyncSession,
    *,
    merchant_id: str,
    livemode: bool,
    event_type: str,
    data: dict[str, Any],
) -> str:
    event_id = new_id("evt")
    payload = {
        "id": event_id,
        "object": "event",
        "type": event_type,
        "livemode": livemode,
        "data": data,
    }
    await session.execute(
        text(
            "INSERT INTO webhook_events (id, merchant_id, livemode, type, payload, request_id) "
            "VALUES (:id, :m, :l, :t, CAST(:p AS jsonb), :r)"
        ),
        {
            "id": event_id,
            "m": merchant_id,
            "l": livemode,
            "t": event_type,
            "p": json.dumps(payload, separators=(",", ":"), sort_keys=True),
            "r": request_id_var.get(),
        },
    )
    return event_id
