from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api import admin, funds, keys, operators, payments, stream, webhooks
from xaalis.api.graphql import graphql_router
from xaalis.core.config import get_settings
from xaalis.core.db import get_session
from xaalis.core.errors import install_error_handlers
from xaalis.core.logging import configure_logging
from xaalis.core.metrics import refresh_gauges
from xaalis.core.middleware import RequestContextMiddleware
from xaalis.core.openapi import install_openapi

configure_logging(get_settings().log_level)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield


app = FastAPI(
    title="Xaalis Gateway",
    version="1.0.0",
    summary="Passerelle de paiement multi-operateurs (mobile money, Senegal)",
    lifespan=lifespan,
)
install_error_handlers(app)
install_openapi(app)
app.add_middleware(RequestContextMiddleware)
for module in (admin, keys, payments, stream, funds, webhooks, operators):
    app.include_router(module.router)
app.include_router(graphql_router, prefix="/graphql", include_in_schema=False)


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
async def readyz(
    response: Response, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, str]:
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable"}
    return {"status": "ready"}


@app.get("/metrics", include_in_schema=False)
async def metrics(session: Annotated[AsyncSession, Depends(get_session)]) -> Response:
    try:
        await refresh_gauges(session)
    except Exception:  # la base peut etre indisponible : on expose quand meme les compteurs
        await session.rollback()
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
