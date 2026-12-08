"""Worker de fond, seed de demonstration et verification de signature cote marchand."""

import time

from sqlalchemy import text

from tests.conftest import World
from tests.helpers import create_intent, make_merchant
from xaalis import seed
from xaalis.core.db import get_sessionmaker
from xaalis.webhooks.delivery import sign_payload
from xaalis.webhooks.verify import verify_webhook
from xaalis.worker import jobs


def test_merchant_side_signature_verification() -> None:
    now = int(time.time())
    header = sign_payload("whsec_x", "{}", now)
    assert verify_webhook("whsec_x", b"{}", header)
    assert not verify_webhook("whsec_autre", b"{}", header)
    assert not verify_webhook("whsec_x", b"{ }", header)
    assert not verify_webhook("whsec_x", b"{}", None)
    assert not verify_webhook("whsec_x", b"{}", "t=abc,v1=")
    assert not verify_webhook("whsec_x", b"{}", header, now=now + 3600)


async def test_worker_runs_one_tick_and_the_daily_job(world: World) -> None:
    stats = await jobs.run_once(get_sessionmaker())
    assert "expired" in stats
    assert "settled_intents" in await jobs.run_daily(get_sessionmaker())


async def test_expired_idempotency_keys_are_purged(world: World) -> None:
    merchant = await make_merchant(world.client)
    await create_intent(world, merchant, 1_000, key="ancienne")
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text(
                "UPDATE idempotency_keys SET created_at = now() - interval '25 hours' "
                "WHERE merchant_id = :m"
            ),
            {"m": merchant.id},
        )
    await jobs.run_daily(get_sessionmaker())
    assert (await create_intent(world, merchant, 2_000, key="ancienne")).status_code == 201


async def test_demo_seed_is_idempotent(world: World) -> None:
    await seed.seed()
    await seed.seed()
