"""Marchand de demonstration : recoit et verifie les webhooks - squelette."""

from fastapi import FastAPI

app = FastAPI(title="Merchant demo")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
