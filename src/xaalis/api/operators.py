import hashlib
import hmac
import json
from typing import Annotated, Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import PROBLEMS
from xaalis.core.config import get_settings
from xaalis.core.db import get_session
from xaalis.core.errors import ProblemError
from xaalis.payments.breaker import OPERATORS
from xaalis.payments.service import process_callback

router = APIRouter(tags=["operators"])


class CallbackAck(BaseModel):
    status: str


def verify_operator_signature(body: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    expected = hmac.new(get_settings().operator_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def parse_callback_body(body: bytes, content_type: str) -> dict[str, str]:
    try:
        if content_type.startswith("application/x-www-form-urlencoded"):
            return dict(parse_qsl(body.decode(), keep_blank_values=True))
        data: Any = json.loads(body)
    except (UnicodeDecodeError, ValueError):
        raise ProblemError(
            422, "invalid_callback", "Invalid callback", "Corps illisible."
        ) from None
    if not isinstance(data, dict):
        raise ProblemError(422, "invalid_callback", "Invalid callback", "Objet attendu.")
    return {str(k): str(v) for k, v in data.items()}


def reject_nul(fields: dict[str, str]) -> dict[str, str]:
    """PostgreSQL refuse l'octet nul : on repond 422 plutot que 500."""
    if any("\x00" in key + value for key, value in fields.items()):
        raise ProblemError(422, "invalid_callback", "Invalid callback", "Caractere interdit.")
    return fields


@router.post(
    "/v1/operators/{operator}/callback",
    response_model=CallbackAck,
    responses=PROBLEMS,
    summary="Callback d'un operateur (signature X-Operator-Signature, JSON ou formulaire)",
)
async def operator_callback(
    operator: str,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    signature: Annotated[str | None, Header(alias="X-Operator-Signature")] = None,
) -> CallbackAck:
    if operator not in OPERATORS:
        raise ProblemError(404, "not_found", "Not found", "Operateur inconnu.")
    body = await request.body()
    if not verify_operator_signature(body, signature):
        raise ProblemError(401, "invalid_signature", "Invalid signature", "Signature invalide.")
    fields = reject_nul(parse_callback_body(body, request.headers.get("content-type", "")))
    outcome = await process_callback(session, operator, fields)
    await session.commit()
    return CallbackAck(status=outcome)
