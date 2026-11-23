"""Simulateur des trois operateurs (Go Pay, Teranga Money, Ndiaga Cash) - squelette."""

from fastapi import FastAPI

app = FastAPI(title="Operators simulator")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
