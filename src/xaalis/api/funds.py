from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import PROBLEMS, IdemKey
from xaalis.api.schemas import BalanceOut, PayoutOut, RefundCreate, RefundOut
from xaalis.core.auth import Principal, authenticate, require_signature
from xaalis.core.db import get_session
from xaalis.core.idempotency import run_idempotent
from xaalis.payments import funds

router = APIRouter(tags=["funds"])


@router.post(
    "/v1/refunds",
    status_code=201,
    response_model=None,
    responses={201: {"model": RefundOut}, **PROBLEMS},
    summary="Remboursement total ou partiel (sk_ + signature HMAC)",
)
async def post_refund(
    request: Request,
    body: RefundCreate,
    principal: Annotated[Principal, Depends(authenticate)],
    _signature: Annotated[None, Depends(require_signature)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: IdemKey = None,
) -> Response:
    async def handler() -> tuple[int, BaseModel]:
        refund = await funds.create_refund(
            session,
            merchant_id=principal.merchant_id,
            livemode=principal.livemode,
            intent_id=body.payment_intent,
            amount=body.amount,
            reason=body.reason,
        )
        return 201, RefundOut.model_validate(refund)

    return await run_idempotent(request, session, principal, idempotency_key, handler)


@router.get("/v1/balance", response_model=BalanceOut, responses=PROBLEMS)
async def get_balance(
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> BalanceOut:
    balances = await funds.get_balances(session, principal.merchant_id, principal.livemode)
    return BalanceOut(
        livemode=principal.livemode,
        pending=balances.pending,
        available=balances.available,
        paid_out=balances.paid_out,
    )


@router.post(
    "/v1/payouts",
    status_code=201,
    response_model=None,
    responses={201: {"model": PayoutOut}, **PROBLEMS},
    summary="Vire tout le solde available (sk_ + signature HMAC)",
)
async def post_payout(
    request: Request,
    principal: Annotated[Principal, Depends(authenticate)],
    _signature: Annotated[None, Depends(require_signature)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: IdemKey = None,
) -> Response:
    async def handler() -> tuple[int, BaseModel]:
        payout = await funds.create_payout(
            session, merchant_id=principal.merchant_id, livemode=principal.livemode
        )
        return 201, PayoutOut.model_validate(payout)

    return await run_idempotent(request, session, principal, idempotency_key, handler)
