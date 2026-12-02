"""SSE : GET /v1/payment-intents/{id}/stream (lot 7). Une session par interrogation, jamais de
transaction ouverte pendant la duree du flux."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from xaalis.api.common import PROBLEMS, ObjectId, intent_out
from xaalis.core.auth import Principal, authenticate_any
from xaalis.core.config import get_settings
from xaalis.core.db import get_session, get_sessionmaker
from xaalis.payments.serializers import iso
from xaalis.payments.service import find_intent

router = APIRouter(tags=["payment-intents"])

FINAL = frozenset({"succeeded", "failed", "canceled", "expired", "refunded"})
MAX_STREAM_SECONDS = 20 * 60


@router.get(
    "/v1/payment-intents/{intent_id}/stream",
    responses={200: {"content": {"text/event-stream": {}}}, **PROBLEMS},
    summary="Flux SSE des changements d'etat (pk_ ou sk_)",
)
async def stream_payment_intent(
    intent_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate_any)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> EventSourceResponse:
    row = await find_intent(session, principal.merchant_id, principal.livemode, intent_id)
    snapshot = intent_out(row).model_dump(mode="json")
    last_id = (
        await session.execute(
            text("SELECT COALESCE(max(id), 0) FROM payment_events WHERE intent_id = :i"),
            {"i": intent_id},
        )
    ).scalar_one()
    await session.rollback()  # libere la connexion : pas de transaction pendant le flux

    async def events() -> AsyncIterator[dict[str, Any]]:
        yield {"event": "snapshot", "id": str(last_id), "data": json.dumps(snapshot)}
        if snapshot["status"] in FINAL:
            return
        cursor = int(last_id)
        deadline = time.monotonic() + MAX_STREAM_SECONDS
        poll = get_settings().sse_poll_ms / 1000
        while time.monotonic() < deadline:
            await asyncio.sleep(poll)
            async with get_sessionmaker()() as poll_session:
                rows = (
                    await poll_session.execute(
                        text(
                            "SELECT id, old_status, new_status, cause, created_at "
                            "FROM payment_events WHERE intent_id = :i AND id > :c ORDER BY id"
                        ),
                        {"i": intent_id, "c": cursor},
                    )
                ).all()
            for event in rows:
                cursor = event.id
                payload = {
                    "id": intent_id,
                    "status": event.new_status,
                    "previous_status": event.old_status,
                    "cause": event.cause,
                    "occurred_at": iso(event.created_at),
                }
                yield {"event": "status", "id": str(event.id), "data": json.dumps(payload)}
                if event.new_status in FINAL:
                    return

    return EventSourceResponse(events(), ping=15)
