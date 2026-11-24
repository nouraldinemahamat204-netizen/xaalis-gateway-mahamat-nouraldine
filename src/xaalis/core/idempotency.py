"""Idempotence des POST (lot 2), stockee en base (24 h).

Principe : la cle est inseree DANS la meme transaction que l'effet. Une requete concurrente avec
la meme cle bloque sur l'index unique jusqu'au commit de la premiere, puis rejoue sa reponse.
Seules les reponses de succes sont stockees : une erreur annule la transaction (donc la cle) et la
requete peut etre reessayee.
"""

import hashlib
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.auth import Principal
from xaalis.core.errors import ProblemError

REPLAY_HEADER = "Idempotent-Replayed"

Handler = Callable[[], Awaitable[tuple[int, BaseModel]]]


def _response(status: int, body: bytes, *, replayed: bool = False) -> Response:
    headers = {REPLAY_HEADER: "true"} if replayed else None
    return Response(
        content=body, status_code=status, media_type="application/json", headers=headers
    )


async def run_idempotent(
    request: Request,
    session: AsyncSession,
    principal: Principal,
    key: str | None,
    handler: Handler,
) -> Response:
    if key is None:
        status, model = await handler()
        await session.commit()
        return _response(status, model.model_dump_json().encode())

    raw_body = await request.body()
    request_hash = hashlib.sha256(
        request.method.encode() + b"\n" + request.url.path.encode() + b"\n" + raw_body
    ).hexdigest()
    params = {
        "m": principal.merchant_id,
        "l": principal.livemode,
        "k": key,
        "h": request_hash,
    }
    inserted = (
        await session.execute(
            text(
                "INSERT INTO idempotency_keys (merchant_id, livemode, key, request_hash) "
                "VALUES (:m, :l, :k, :h) ON CONFLICT DO NOTHING RETURNING request_hash"
            ),
            params,
        )
    ).first()

    if inserted is not None:
        status, model = await handler()
        body = model.model_dump_json().encode()
        await session.execute(
            text(
                "UPDATE idempotency_keys SET response_status = :s, response_body = :b "
                "WHERE merchant_id = :m AND livemode = :l AND key = :k"
            ),
            {**{k: v for k, v in params.items() if k != "h"}, "s": status, "b": body.decode()},
        )
        await session.commit()
        return _response(status, body)

    stored = (
        await session.execute(
            text(
                "SELECT request_hash, response_status, response_body FROM idempotency_keys "
                "WHERE merchant_id = :m AND livemode = :l AND key = :k"
            ),
            {"m": principal.merchant_id, "l": principal.livemode, "k": key},
        )
    ).one()
    if stored.request_hash != request_hash:
        raise ProblemError(
            422,
            "idempotency_key_reused",
            "Idempotency key reused",
            "Cette cle d'idempotence a deja ete utilisee avec une requete differente.",
        )
    if stored.response_status is None:
        raise ProblemError(
            409,
            "idempotency_in_progress",
            "Request in progress",
            "Une requete avec cette cle est en cours de traitement.",
        )
    return _response(stored.response_status, stored.response_body.encode(), replayed=True)
