import secrets
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import PROBLEMS, ObjectId
from xaalis.api.schemas import (
    ReplayOut,
    WebhookDeliveryOut,
    WebhookEndpointCreate,
    WebhookEndpointOut,
    WebhookEventOut,
)
from xaalis.core.auth import Principal, authenticate
from xaalis.core.db import get_session
from xaalis.core.errors import ProblemError
from xaalis.core.ids import new_id
from xaalis.webhooks.delivery import replay_event
from xaalis.webhooks.ssrf import validate_webhook_url

router = APIRouter(tags=["webhooks"])


@router.post(
    "/v1/webhook-endpoints",
    status_code=201,
    response_model=WebhookEndpointOut,
    responses=PROBLEMS,
    summary="Enregistre une URL (le secret n'est affiche qu'une fois)",
)
async def create_webhook_endpoint(
    body: WebhookEndpointCreate,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WebhookEndpointOut:
    await validate_webhook_url(body.url, livemode=principal.livemode)  # SSRF (API7)
    secret = f"whsec_{secrets.token_urlsafe(24)}"
    row = (
        (
            await session.execute(
                text(
                    "INSERT INTO webhook_endpoints (id, merchant_id, livemode, url, secret, events) "
                    "VALUES (:id, :m, :l, :u, :s, CAST(:e AS text[])) "
                    "RETURNING id, url, events, livemode, created_at"
                ),
                {
                    "id": new_id("we"),
                    "m": principal.merchant_id,
                    "l": principal.livemode,
                    "u": body.url,
                    "s": secret,
                    "e": body.events,
                },
            )
        )
        .mappings()
        .one()
    )
    await session.commit()
    return WebhookEndpointOut(
        id=row["id"],
        url=row["url"],
        events=list(row["events"]),
        livemode=row["livemode"],
        secret=secret,
        created_at=row["created_at"],
    )


@router.get(
    "/v1/webhook-events/{event_id}",
    response_model=WebhookEventOut,
    responses=PROBLEMS,
    summary="Detail d'un evenement et de ses livraisons",
)
async def get_webhook_event(
    event_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WebhookEventOut:
    event = (
        (
            await session.execute(
                text(
                    "SELECT id, type, livemode, payload, created_at FROM webhook_events "
                    "WHERE id = :id AND merchant_id = :m AND livemode = :l"
                ),
                {"id": event_id, "m": principal.merchant_id, "l": principal.livemode},
            )
        )
        .mappings()
        .first()
    )
    if event is None:
        raise ProblemError(404, "not_found", "Not found", "Evenement introuvable.")
    deliveries = (
        (
            await session.execute(
                text(
                    "SELECT endpoint_id, status, attempts, next_attempt_at, last_status_code, "
                    "last_error FROM webhook_deliveries WHERE event_id = :id ORDER BY id"
                ),
                {"id": event_id},
            )
        )
        .mappings()
        .all()
    )
    return WebhookEventOut(
        id=event["id"],
        type=event["type"],
        livemode=event["livemode"],
        created_at=event["created_at"],
        payload=event["payload"],
        deliveries=[WebhookDeliveryOut.model_validate(dict(d)) for d in deliveries],
    )


@router.post(
    "/v1/webhook-events/{event_id}/replay",
    status_code=202,
    response_model=ReplayOut,
    responses=PROBLEMS,
    summary="Renvoie un evenement, meme depuis la dead letter",
)
async def replay_webhook_event(
    event_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ReplayOut:
    if not await replay_event(session, principal.merchant_id, principal.livemode, event_id):
        raise ProblemError(404, "not_found", "Not found", "Evenement introuvable.")
    await session.commit()
    return ReplayOut(id=event_id)
