from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from xaalis.core.config import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().database_url, pool_size=20, max_overflow=10)
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    """Dependance FastAPI : une session par requete.

    Le commit est EXPLICITE dans chaque route (``await session.commit()``) : avec les
    dependances a ``yield``, le code de sortie s'execute apres l'envoi de la reponse, donc
    un commit tardif pourrait echouer apres un 201 deja envoye. Sans commit, la fermeture
    de la session annule (rollback) toute transaction ouverte.
    """
    async with get_sessionmaker()() as session:
        yield session
