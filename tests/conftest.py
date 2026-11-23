"""Fixtures PostgreSQL reel (Testcontainers) - pas de SQLite."""

import os
import subprocess
import sys
from collections.abc import Iterator

import pytest

try:
    from testcontainers.postgres import PostgresContainer
except ImportError:  # pragma: no cover
    PostgresContainer = None  # type: ignore[assignment,misc]


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """URL d'une base migree. Utilise DATABASE_URL (CI) sinon lance un conteneur."""
    existing = os.environ.get("DATABASE_URL")
    if existing:
        yield existing
        return
    if PostgresContainer is None:  # pragma: no cover
        pytest.skip("testcontainers indisponible et DATABASE_URL non defini")
    with PostgresContainer("postgres:16", driver="asyncpg") as pg:
        url = pg.get_connection_url()
        os.environ["DATABASE_URL"] = url
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
        yield url
