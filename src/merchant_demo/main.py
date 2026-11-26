"""Marchand de demonstration : recoit, verifie et deduplique les webhooks Xaalis.

Ordre non garanti (lot 5) : chaque evenement porte un `id` unique ; le marchand doit (1) ignorer
un id deja traite, (2) ne pas supposer l'ordre (ex. `payment.succeeded` peut arriver apres un
`refund.succeeded`) et relire l'objet via GET /v1/payment-intents/{id} si l'etat compte.
"""

import json
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from xaalis.core.config import get_settings
from xaalis.webhooks.verify import verify_webhook

app = FastAPI(title="Merchant demo")

RECEIVED: list[dict[str, Any]] = []
SEEN: set[str] = set()
FAIL_NEXT = {"count": 0}


class FailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(ge=0, le=1000)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks")
async def webhooks(
    request: Request,
    signature: Annotated[str | None, Header(alias="X-Xaalis-Signature")] = None,
) -> JSONResponse:
    body = await request.body()
    if not verify_webhook(get_settings().demo_webhook_secret, body, signature):
        return JSONResponse({"error": "invalid signature"}, status_code=400)
    if FAIL_NEXT["count"] > 0:  # pour la demo du dead letter
        FAIL_NEXT["count"] -= 1
        return JSONResponse({"error": "simulated failure"}, status_code=500)
    event = json.loads(body)
    duplicate = event["id"] in SEEN
    if not duplicate:
        SEEN.add(event["id"])
        RECEIVED.append(event)
    return JSONResponse({"received": True, "duplicate": duplicate})


@app.get("/events")
async def events() -> list[dict[str, Any]]:
    return RECEIVED


@app.post("/_fail")
async def fail(body: FailRequest) -> dict[str, int]:
    FAIL_NEXT["count"] = body.count
    return {"fail_next": body.count}


@app.post("/_reset")
async def reset() -> dict[str, str]:
    RECEIVED.clear()
    SEEN.clear()
    FAIL_NEXT["count"] = 0
    return {"status": "reset"}
