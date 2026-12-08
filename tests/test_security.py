"""BOLA (API1) et SSRF (API7) de bout en bout."""

import json

import pytest

from tests.conftest import World
from tests.helpers import (
    admin_headers,
    create_intent,
    make_live_merchant,
    make_merchant,
    pay,
)
from xaalis.webhooks.ssrf import is_blocked_ip


async def test_bola_another_merchant_sees_nothing(world: World) -> None:
    owner = await make_merchant(world.client, "A")
    intruder = await make_merchant(world.client, "B")
    intent_id = (await pay(world, owner))["id"]
    base = f"/v1/payment-intents/{intent_id}"

    for method, url in (
        ("GET", base),
        ("GET", base + "/stream"),
        ("POST", base + "/confirm"),
        ("POST", base + "/cancel"),
    ):
        response = await world.client.request(method, url, headers=intruder.headers)
        assert response.status_code == 404, (method, url)
    public = {"Authorization": f"Bearer {intruder.public_key}"}
    assert (await world.client.get(base, headers=public)).status_code == 404

    raw = json.dumps({"payment_intent": intent_id}).encode()
    refund = await world.client.post("/v1/refunds", content=raw, headers=intruder.signed_raw(raw))
    assert refund.status_code == 404
    listing = await world.client.get("/v1/payment-intents", headers=intruder.headers)
    assert listing.json()["data"] == []


async def test_bola_webhook_events_are_private(world: World) -> None:
    from sqlalchemy import text

    from xaalis.core.db import get_sessionmaker

    owner = await make_merchant(world.client, "A")
    intruder = await make_merchant(world.client, "B")
    await pay(world, owner)
    async with get_sessionmaker()() as session:
        event_id = (
            await session.execute(
                text("SELECT id FROM webhook_events WHERE merchant_id = :m LIMIT 1"),
                {"m": owner.id},
            )
        ).scalar_one()
    url = f"/v1/webhook-events/{event_id}"
    assert (await world.client.get(url, headers=owner.headers)).status_code == 200
    assert (await world.client.get(url, headers=intruder.headers)).status_code == 404
    assert (await world.client.post(url + "/replay", headers=intruder.headers)).status_code == 404


async def test_bola_test_and_live_are_isolated(world: World) -> None:
    live = await make_live_merchant(world.client)
    other_test = await make_merchant(world.client)
    intent_id = (await create_intent(world, live)).json()["id"]
    response = await world.client.get(
        f"/v1/payment-intents/{intent_id}", headers=other_test.headers
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://192.168.1.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://100.100.100.200/hook",
        "https://[::1]/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://service.internal/hook",
        "https://user:pw@example.com/hook",
    ],
)
async def test_ssrf_live_webhook_urls_are_refused(world: World, url: str) -> None:
    merchant = await make_live_merchant(world.client)
    response = await world.client.post(
        "/v1/webhook-endpoints", json={"url": url}, headers=merchant.headers
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_webhook_url"


def test_ssrf_carrier_grade_nat_is_blocked() -> None:
    assert is_blocked_ip("100.64.0.1")
    assert not is_blocked_ip("8.8.8.8")


async def test_method_not_allowed_lists_every_method(world: World) -> None:
    response = await world.client.options("/v1/payment-intents")
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, POST"


async def test_admin_inputs_are_validated(world: World) -> None:
    for url, body in (
        ("/v1/admin/merchants", {"name": "a\x00b"}),
        ("/v1/admin/settlements", {"date": 0}),
        ("/v1/admin/reconciliations", {"date": 0}),
    ):
        response = await world.client.post(url, json=body, headers=admin_headers())
        assert response.status_code == 422, url
