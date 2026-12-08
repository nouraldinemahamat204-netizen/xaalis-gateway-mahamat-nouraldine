from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import PROBLEMS
from xaalis.api.schemas import RotatedKeyOut
from xaalis.core.auth import Principal, authenticate
from xaalis.core.db import get_session
from xaalis.merchants.service import rotate_secret_key

router = APIRouter(prefix="/v1/api-keys", tags=["api-keys"])


@router.post("/rotate", status_code=201, response_model=RotatedKeyOut, responses=PROBLEMS)
async def rotate(
    principal: Annotated[Principal, Depends(authenticate)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> RotatedKeyOut:
    """Rotation de la cle secrete : l'ancienne reste valide 24 h."""
    rotated = await rotate_secret_key(session, principal.merchant_id, principal.livemode)
    await session.commit()
    return RotatedKeyOut(
        livemode=rotated.keys.livemode,
        publishable_key=rotated.keys.publishable_key,
        secret_key=rotated.keys.secret_key,
        previous_key_expires_at=rotated.previous_key_expires_at,
    )
