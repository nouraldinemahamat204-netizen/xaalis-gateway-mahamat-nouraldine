from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.schemas import ApiKeysOut, MerchantCreate, MerchantOut
from xaalis.core.auth import AdminPrincipal, require_admin
from xaalis.core.db import get_session
from xaalis.merchants.service import create_merchant

router = APIRouter(prefix="/v1/admin", tags=["admin"])


@router.post("/merchants", status_code=201, response_model=MerchantOut)
async def post_merchant(
    body: MerchantCreate,
    _admin: Annotated[AdminPrincipal, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> MerchantOut:
    """Cree un marchand et renvoie ses cles test (la cle secrete n'est montree qu'une fois)."""
    created = await create_merchant(session, body.name)
    await session.commit()  # avant l'envoi de la reponse
    return MerchantOut(
        id=created.id,
        name=created.name,
        api_keys=ApiKeysOut(
            livemode=created.keys.livemode,
            publishable_key=created.keys.publishable_key,
            secret_key=created.keys.secret_key,
        ),
    )
