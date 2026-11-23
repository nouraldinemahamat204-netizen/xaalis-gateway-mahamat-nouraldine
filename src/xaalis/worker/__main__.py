"""Worker : expiration des intents, outbox/webhooks, rapprochement, reglement (a venir)."""

import asyncio

import structlog

log = structlog.get_logger()


async def main() -> None:
    log.info("worker.started")
    while True:  # noqa: ASYNC110 - boucle de polling de l'outbox (a remplacer)
        # TODO : boucle outbox (SELECT ... FOR UPDATE SKIP LOCKED), expiration, relances
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
