"""Concurrence sur PostgreSQL reel : remboursements simultanes et idempotence."""

import asyncio
import json
from collections.abc import Callable

from sqlalchemy import text

from tests.conftest import World
from tests.helpers import Merchant, create_intent, get_intent, make_merchant, pay
from xaalis.core.db import get_sessionmaker
from xaalis.ledger.service import health


async def _count(sql: str, **params: object) -> int:
    async with get_sessionmaker()() as session:
        return int((await session.execute(text(sql), params)).scalar_one())


def _refund_request(merchant: Merchant, intent_id: str, amount: int, key: str | None = None):  # type: ignore[no-untyped-def]
    raw = json.dumps({"payment_intent": intent_id, "amount": amount}).encode()
    return raw, merchant.signed_raw(raw, key=key)


async def test_xg09_50_concurrent_refunds_never_exceed_the_payment(
    world: World, settings_override: Callable[..., None]
) -> None:
    settings_override(rate_limit_key_per_minute=1000)
    merchant = await make_merchant(world.client)
    await pay(world, merchant, amount=50_000)  # alimente le solde au-dela du paiement teste
    intent = await pay(world, merchant, amount=10_000)

    raw, headers = _refund_request(merchant, intent["id"], 1_000)
    responses = await asyncio.gather(
        *(world.client.post("/v1/refunds", content=raw, headers=headers) for _ in range(50))
    )

    codes = [r.status_code for r in responses]
    assert codes.count(201) == 10, codes
    assert codes.count(409) == 40, codes
    after = await get_intent(world, merchant, intent["id"])
    assert after["amount_refunded"] == 10_000
    assert after["status"] == "refunded"
    assert (
        await _count("SELECT sum(amount) FROM refunds WHERE intent_id = :i", i=intent["id"])
        == 10_000
    )
    async with get_sessionmaker()() as session:
        assert (await health(session))["balanced"] is True


async def test_20_concurrent_idempotent_creations_create_one_intent(world: World) -> None:
    merchant = await make_merchant(world.client)
    responses = await asyncio.gather(
        *(create_intent(world, merchant, key="meme-cle") for _ in range(20))
    )

    assert [r.status_code for r in responses] == [201] * 20
    assert len({r.content for r in responses}) == 1
    replayed = [r for r in responses if r.headers.get("Idempotent-Replayed") == "true"]
    assert len(replayed) == 19
    assert (
        await _count("SELECT count(*) FROM payment_intents WHERE merchant_id = :m", m=merchant.id)
        == 1
    )


async def test_20_concurrent_idempotent_refunds_move_money_once(world: World) -> None:
    merchant = await make_merchant(world.client)
    intent = await pay(world, merchant)
    raw, headers = _refund_request(merchant, intent["id"], 500, key="remboursement-1")

    responses = await asyncio.gather(
        *(world.client.post("/v1/refunds", content=raw, headers=headers) for _ in range(20))
    )

    assert [r.status_code for r in responses] == [201] * 20
    assert len({r.json()["id"] for r in responses}) == 1
    assert (await get_intent(world, merchant, intent["id"]))["amount_refunded"] == 500


async def test_idempotency_key_reused_with_another_body_is_rejected(world: World) -> None:
    merchant = await make_merchant(world.client)
    assert (await create_intent(world, merchant, 1_000, key="k1")).status_code == 201
    other = await create_intent(world, merchant, 2_000, key="k1")
    assert other.status_code == 422
    assert other.json()["code"] == "idempotency_key_reused"
