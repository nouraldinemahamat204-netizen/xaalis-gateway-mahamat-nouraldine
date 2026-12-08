"""Fixtures : PostgreSQL reel (Testcontainers, ou DATABASE_URL en CI) - jamais SQLite.

La fixture `world` branche en memoire (ASGITransport) la passerelle, le simulateur d'operateurs
et un faux marchand de webhooks : tout le flux (confirm -> callback -> webhook) est deterministe.
"""

import os
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from xaalis.core.config import get_settings

try:
    from testcontainers.postgres import PostgresContainer
except ImportError:  # pragma: no cover
    PostgresContainer = None  # type: ignore[assignment,misc]


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """URL d'une base migree. Utilise DATABASE_URL (CI) sinon lance un conteneur."""
    existing = os.environ.get("DATABASE_URL")
    container = None
    if existing:
        url = existing
    else:
        if PostgresContainer is None:  # pragma: no cover
            pytest.skip("testcontainers indisponible et DATABASE_URL non defini")
        container = PostgresContainer("postgres:16", driver="asyncpg")
        container.start()
        url = container.get_connection_url()
        os.environ["DATABASE_URL"] = url
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    os.environ["REDIS_URL"] = ""  # limiteur en memoire : pas de Redis requis pour les tests
    get_settings.cache_clear()
    try:
        yield url
    finally:
        if container is not None:
            container.stop()


@dataclass
class Hooks:
    """Faux marchand : enregistre les webhooks recus et renvoie le code configure."""

    received: list[httpx.Request] = field(default_factory=list)
    status: int = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.received.append(request)
        return httpx.Response(self.status)


@dataclass
class World:
    client: httpx.AsyncClient  # la passerelle
    sim: httpx.AsyncClient  # le simulateur d'operateurs
    hooks: Hooks


@pytest.fixture
async def world(database_url: str) -> AsyncIterator[World]:
    from operators_sim import main as sim_main
    from xaalis.core.db import get_sessionmaker
    from xaalis.core.ratelimit import get_limiter
    from xaalis.main import app
    from xaalis.payments.breaker import reset_breakers
    from xaalis.payments.operator_client import set_http_client
    from xaalis.webhooks.delivery import set_http

    assert database_url
    # Base reutilisee en local : les paiements restes en cours bloqueraient le payeur (XG-14).
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text("UPDATE payment_intents SET status = 'expired' WHERE status = 'processing'")
        )
    get_limiter().reset()
    reset_breakers()
    sim_main.STATE.__init__()  # type: ignore[misc]
    gateway = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway")
    sim = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sim_main.app), base_url="http://operators"
    )
    hooks = Hooks()
    set_http_client(sim)
    sim_main.set_callback_client(gateway)
    set_http(httpx.AsyncClient(transport=httpx.MockTransport(hooks.handler)))
    # Simulateur deterministe : latence nulle, aucun echec, aucun doublon.
    await sim.post(
        "/_chaos",
        json={
            "latency_min_ms": 0,
            "latency_max_ms": 0,
            "failure_permille": 0,
            "duplicate_callback": False,
        },
    )
    try:
        yield World(client=gateway, sim=sim, hooks=hooks)
    finally:
        await sim_main.drain()
        set_http_client(None)
        sim_main.set_callback_client(None)
        set_http(None)
        await gateway.aclose()
        await sim.aclose()


@pytest.fixture
def settings_override(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def apply(**values: Any) -> None:
        settings = get_settings()
        for key, value in values.items():
            monkeypatch.setattr(settings, key, value)

    return apply
