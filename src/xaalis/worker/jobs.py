"""Taches de fond : expiration, outbox -> livraisons, envoi des webhooks, rapprochement et
reglement quotidiens. Chaque etape est une transaction independante : une panne n'en bloque
pas une autre."""

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from xaalis.payments.funds import settle
from xaalis.payments.service import expire_due
from xaalis.reconciliation.service import run_reconciliation
from xaalis.webhooks.delivery import deliver_due, fan_out

log = structlog.get_logger()


async def run_daily(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Rapproche la veille (une fois), puis regle (T+1) les paiements rapproches."""
    today = datetime.now(UTC).date()
    yesterday = today - timedelta(days=1)
    result: dict[str, int] = {}
    async with sessionmaker() as session, session.begin():
        await session.execute(
            text("DELETE FROM idempotency_keys WHERE created_at < now() - interval '24 hours'")
        )
    async with sessionmaker() as session, session.begin():
        exists = (
            await session.execute(
                text("SELECT 1 FROM reconciliation_runs WHERE run_date = :d"), {"d": yesterday}
            )
        ).first()
    if exists is None:
        try:
            async with sessionmaker() as session, session.begin():
                result.update(await run_reconciliation(session, yesterday))
        except Exception as exc:
            log.error("worker.reconciliation_failed", error=str(exc))
            async with sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "INSERT INTO reconciliation_runs (run_date, status, error, finished_at) "
                        "VALUES (:d, 'failed', :e, now()) ON CONFLICT (run_date) DO NOTHING"
                    ),
                    {"d": yesterday, "e": str(exc)[:500]},
                )
    async with sessionmaker() as session, session.begin():
        result.update(await settle(session, today))
    return result


async def run_once(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Un tour de worker (appele en boucle, et directement par les tests)."""
    stats: dict[str, int] = {}
    async with sessionmaker() as session, session.begin():
        stats["expired"] = await expire_due(session)
    async with sessionmaker() as session, session.begin():
        stats["fanned_out"] = await fan_out(session)
    for key, value in (await deliver_due(sessionmaker)).items():
        stats[key] = value
    return stats
