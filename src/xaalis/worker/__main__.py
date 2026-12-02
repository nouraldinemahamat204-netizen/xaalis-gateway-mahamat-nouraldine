"""Worker : expiration des intents, outbox/webhooks, rapprochement et reglement quotidiens."""

import asyncio
import time
import uuid

import structlog

from xaalis.core.config import get_settings
from xaalis.core.db import get_sessionmaker
from xaalis.core.logging import configure_logging, request_id_var
from xaalis.worker.jobs import run_daily, run_once

log = structlog.get_logger()
DAILY_EVERY_SECONDS = 60


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    sessionmaker = get_sessionmaker()
    log.info("worker.started")
    last_daily = 0.0
    while True:  # noqa: ASYNC110 - boucle de sondage de l'outbox, voir ADR 0003
        request_id_var.set(f"wrk_{uuid.uuid4().hex[:12]}")
        try:
            stats = await run_once(sessionmaker)
            if any(stats.values()):
                log.info("worker.tick", **stats)
            if time.monotonic() - last_daily >= DAILY_EVERY_SECONDS:
                last_daily = time.monotonic()
                await run_daily(sessionmaker)
        except Exception as exc:
            log.error("worker.error", error=type(exc).__name__, detail=str(exc)[:300])
        await asyncio.sleep(settings.worker_interval_ms / 1000)


if __name__ == "__main__":
    asyncio.run(main())
