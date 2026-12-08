"""SSE, GraphQL, livraison des webhooks (relances, dead letter, replay) et worker."""

from sqlalchemy import text

from tests.conftest import World
from tests.helpers import Merchant, create_intent, make_merchant, pay
from xaalis.core.db import get_sessionmaker
from xaalis.webhooks.delivery import MAX_ATTEMPTS, deliver_due, fan_out


async def test_sse_final_intent_sends_snapshot_and_closes(world: World) -> None:
    merchant = await make_merchant(world.client)
    paid = await pay(world, merchant)
    response = await world.client.get(
        f"/v1/payment-intents/{paid['id']}/stream",
        headers={"Authorization": f"Bearer {merchant.public_key}"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: snapshot" in response.text
    assert "succeeded" in response.text


async def test_sse_pushes_status_changes(world: World) -> None:
    import asyncio

    merchant = await make_merchant(world.client)
    intent_id = (await create_intent(world, merchant)).json()["id"]
    stream = asyncio.create_task(
        world.client.get(f"/v1/payment-intents/{intent_id}/stream", headers=merchant.headers)
    )
    await asyncio.sleep(0.5)
    await world.client.post(f"/v1/payment-intents/{intent_id}/cancel", headers=merchant.headers)
    response = await asyncio.wait_for(stream, timeout=10)
    assert "event: status" in response.text
    assert "canceled" in response.text


async def _graphql(world: World, merchant: Merchant, query: str):  # type: ignore[no-untyped-def]
    return await world.client.post("/graphql", json={"query": query}, headers=merchant.headers)


async def test_graphql_is_scoped_to_the_merchant(world: World) -> None:
    owner = await make_merchant(world.client, "A")
    other = await make_merchant(world.client, "B")
    paid = await pay(world, owner)
    query = """{
      paymentIntents { id payerPhone refunds { id } events { newStatus } }
      volumeByDay { operator volume }
      successRate { operator successRate }
      netRevenue { grossVolume net }
    }"""
    data = (await _graphql(world, owner, query)).json()["data"]
    assert [i["id"] for i in data["paymentIntents"]] == [paid["id"]]
    assert "***" in data["paymentIntents"][0]["payerPhone"]
    assert data["netRevenue"] == {"grossVolume": 10_000, "net": 9_820}
    empty = (await _graphql(world, other, query)).json()["data"]
    assert empty["paymentIntents"] == []
    assert empty["netRevenue"]["grossVolume"] == 0


async def test_graphql_requires_a_secret_key(world: World) -> None:
    response = await world.client.post("/graphql", json={"query": "{ netRevenue { net } }"})
    assert response.status_code == 401


async def _drain_outbox() -> dict[str, int]:
    async with get_sessionmaker()() as session, session.begin():
        await fan_out(session, limit=100_000)
    return await deliver_due(get_sessionmaker(), limit=10_000)


async def test_webhook_retry_dead_letter_and_replay(world: World) -> None:
    merchant = await make_merchant(world.client)
    created = await world.client.post(
        "/v1/webhook-endpoints",
        json={"url": "http://merchant.test/hook"},
        headers=merchant.headers,
    )
    assert created.status_code == 201
    # Reporte les livraisons laissees par d'autres tests : seule la notre doit partir.
    async with get_sessionmaker()() as session, session.begin():
        await fan_out(session, limit=100_000)
        await session.execute(
            text(
                "UPDATE webhook_deliveries SET next_attempt_at = now() + interval '1 day' "
                "WHERE status = 'pending'"
            )
        )
    world.hooks.status = 500
    await pay(world, merchant)
    await _drain_outbox()
    async with get_sessionmaker()() as session:
        event_id = (
            await session.execute(
                text("SELECT id FROM webhook_events WHERE merchant_id = :m"), {"m": merchant.id}
            )
        ).scalar_one()

    for _ in range(MAX_ATTEMPTS - 1):
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(
                text("UPDATE webhook_deliveries SET next_attempt_at = now() WHERE event_id = :e"),
                {"e": event_id},
            )
        await deliver_due(get_sessionmaker(), limit=10_000)

    url = f"/v1/webhook-events/{event_id}"
    delivery = (await world.client.get(url, headers=merchant.headers)).json()["deliveries"][0]
    assert (delivery["status"], delivery["attempts"]) == ("dead", MAX_ATTEMPTS)

    world.hooks.status = 200
    assert (await world.client.post(url + "/replay", headers=merchant.headers)).status_code == 202
    await _drain_outbox()
    delivery = (await world.client.get(url, headers=merchant.headers)).json()["deliveries"][0]
    assert delivery["status"] == "delivered"


async def test_metrics_and_readiness(world: World) -> None:
    assert (await world.client.get("/readyz")).status_code == 200
    assert (await world.client.get("/metrics")).status_code == 200


async def test_key_rotation_keeps_old_key_valid(world: World) -> None:
    merchant = await make_merchant(world.client)
    rotated = await world.client.post("/v1/api-keys/rotate", headers=merchant.headers)
    assert rotated.status_code == 201
    for key in (merchant.secret_key, rotated.json()["secret_key"]):
        response = await world.client.get("/v1/balance", headers={"Authorization": f"Bearer {key}"})
        assert response.status_code == 200
