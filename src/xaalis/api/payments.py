from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import IDENT, PROBLEMS, IdemKey, ObjectId, intent_out
from xaalis.api.schemas import IntentCreate, IntentList, IntentOut
from xaalis.core.auth import Principal, authenticate, authenticate_any
from xaalis.core.db import get_session
from xaalis.core.idempotency import run_idempotent
from xaalis.payments import service

router = APIRouter(prefix="/v1/payment-intents", tags=["payment-intents"])

MAX_PAGE = 100


@router.post(
    "",
    status_code=201,
    response_model=None,
    responses={201: {"model": IntentOut}, **PROBLEMS},
    summary="Cree un intent (statut created)",
)
async def create_payment_intent(
    request: Request,
    body: IntentCreate,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: IdemKey = None,
) -> Response:
    async def handler() -> tuple[int, BaseModel]:
        row = await service.create_intent(
            session,
            merchant_id=principal.merchant_id,
            livemode=principal.livemode,
            amount=body.amount,
            payer_phone=body.payer_phone,
            metadata=body.metadata,
        )
        return 201, intent_out(row)

    return await run_idempotent(request, session, principal, idempotency_key, handler)


@router.get("", response_model=IntentList, responses=PROBLEMS, summary="Liste paginee par curseur")
async def list_payment_intents(
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
    status: Literal[
        "created",
        "processing",
        "succeeded",
        "failed",
        "canceled",
        "expired",
        "partially_refunded",
        "refunded",
    ]
    | None = None,
    limit: Annotated[int, Query(ge=1, description="Plafonne a 100.")] = 10,
    starting_after: Annotated[str | None, Query(max_length=64, pattern=IDENT)] = None,
) -> IntentList:
    rows, has_more = await service.list_intents(
        session,
        merchant_id=principal.merchant_id,
        livemode=principal.livemode,
        status=status,
        limit=min(limit, MAX_PAGE),
        starting_after=starting_after,
    )
    return IntentList(data=[intent_out(r) for r in rows], has_more=has_more)


@router.get(
    "/{intent_id}", response_model=IntentOut, responses=PROBLEMS, summary="Detail (sk_ ou pk_)"
)
async def get_payment_intent(
    intent_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate_any)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> IntentOut:
    row = await service.find_intent(session, principal.merchant_id, principal.livemode, intent_id)
    return intent_out(row)


@router.post(
    "/{intent_id}/confirm",
    status_code=202,
    response_model=None,
    responses={202: {"model": IntentOut}, **PROBLEMS},
    summary="Lance le paiement chez l'operateur (processing)",
)
async def confirm_payment_intent(
    request: Request,
    intent_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: IdemKey = None,
) -> Response:
    async def handler() -> tuple[int, BaseModel]:
        row = await service.confirm_intent(
            session,
            merchant_id=principal.merchant_id,
            livemode=principal.livemode,
            intent_id=intent_id,
        )
        return 202, intent_out(row)

    return await run_idempotent(request, session, principal, idempotency_key, handler)


@router.post("/{intent_id}/cancel", response_model=IntentOut, responses=PROBLEMS)
async def cancel_payment_intent(
    intent_id: ObjectId,
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> IntentOut:
    row = await service.cancel_intent(
        session,
        merchant_id=principal.merchant_id,
        livemode=principal.livemode,
        intent_id=intent_id,
    )
    await session.commit()
    return intent_out(row)
