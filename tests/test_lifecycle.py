"""Machine a etats, bascule d'operateur, callbacks anormaux et expiration."""

import json

from sqlalchemy import text

from operators_sim import main as sim_main
from tests.conftest import World
from tests.helpers import (
    PHONE_77,
    PHONE_78,
    admin_headers,
    confirm,
    create_intent,
    get_intent,
    make_merchant,
    pay,
)
from xaalis.core.db import get_sessionmaker
from xaalis.payments.service import expire_due


async def _callback(world: World, operator: str, fields: dict[str, str]):  # type: ignore[no-untyped-def]
    body = json.dumps(fields).encode()
    return await world.client.post(
        f"/v1/operators/{operator}/callback",
        content=body,
        headers={"X-Operator-Signature": sim_main.sign(body), "Content-Type": "application/json"},
    )


async def _force_expiry(intent_id: str) -> None:
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text(
                "UPDATE payment_intents SET expires_at = now() - interval '1 second' WHERE id = :i"
            ),
            {"i": intent_id},
        )
        await expire_due(session, limit=1000)


async def _processing(world: World, phone: str = PHONE_77):  # type: ignore[no-untyped-def]
    """Intent en processing sans callback automatique (le simulateur est tres lent)."""
    await world.sim.post("/_chaos", json={"latency_min_ms": 60_000, "latency_max_ms": 60_000})
    merchant = await make_merchant(world.client)
    intent_id = (await create_intent(world, merchant, phone=phone)).json()["id"]
    assert (await confirm(world, merchant, intent_id)).status_code == 202
    for task in list(sim_main.STATE.tasks):
        task.cancel()
    return merchant, intent_id


async def test_failed_payment(world: World) -> None:
    await world.sim.post("/_chaos", json={"force_outcome": "failed"})
    merchant = await make_merchant(world.client)
    assert (await pay(world, merchant))["status"] == "failed"


async def test_cancel_then_confirm_is_refused(world: World) -> None:
    merchant = await make_merchant(world.client)
    intent_id = (await create_intent(world, merchant)).json()["id"]
    url = f"/v1/payment-intents/{intent_id}/cancel"
    assert (await world.client.post(url, headers=merchant.headers)).json()["status"] == "canceled"
    for response in (
        await confirm(world, merchant, intent_id),
        await world.client.post(url, headers=merchant.headers),
    ):
        assert response.status_code == 409
        assert response.json()["code"] == "invalid_transition"


async def test_xg07_expiry_and_late_callback(world: World) -> None:
    merchant, intent_id = await _processing(world)
    await _force_expiry(intent_id)
    assert (await get_intent(world, merchant, intent_id))["status"] == "expired"
    late = await _callback(
        world,
        "ndiaga",
        {"operator_ref": f"late_{intent_id}", "reference": intent_id, "status": "success"},
    )
    assert late.json()["status"] == "late"
    assert (await get_intent(world, merchant, intent_id))["status"] == "expired"


async def test_abnormal_callbacks_change_nothing(world: World) -> None:
    merchant, intent_id = await _processing(world)
    base = {"reference": intent_id, "status": "success", "amount": "10000"}

    wrong_operator = await _callback(world, "gopay", {**base, "operator_ref": f"a_{intent_id}"})
    wrong_amount = await _callback(
        world, "ndiaga", {**base, "operator_ref": f"b_{intent_id}", "amount": "1"}
    )
    unknown = await _callback(
        world, "ndiaga", {**base, "operator_ref": f"c_{intent_id}", "reference": "pi_inconnu"}
    )

    assert wrong_operator.json()["status"] == "rejected"
    assert wrong_amount.json()["status"] == "rejected"
    assert unknown.json()["status"] == "unknown_intent"
    assert (await get_intent(world, merchant, intent_id))["status"] == "processing"


async def test_duplicate_callback_credits_once(world: World) -> None:
    merchant, intent_id = await _processing(world)
    fields = {
        "operator_ref": f"dup_{intent_id}",
        "reference": intent_id,
        "status": "success",
        "amount": "10000",
    }
    first = await _callback(world, "ndiaga", fields)
    second = await _callback(world, "ndiaga", fields)
    assert (first.json()["status"], second.json()["status"]) == ("processed", "duplicate")
    balance = (await world.client.get("/v1/balance", headers=merchant.headers)).json()
    assert balance["pending"] == 9_820


async def test_bad_callbacks_are_rejected(world: World) -> None:
    unsigned = await world.client.post("/v1/operators/gopay/callback", content=b"{}")
    assert unsigned.status_code == 401
    assert (await _callback(world, "inconnu", {})).status_code == 404
    assert (await _callback(world, "gopay", {"status": "success"})).status_code == 422
    nul = {"operator_ref": "a\x00b", "reference": "x", "status": "success"}
    assert (await _callback(world, "gopay", nul)).status_code == 422


async def test_failover_when_cheapest_operator_is_down(world: World) -> None:
    await world.sim.post("/_chaos", json={"operator": "ndiaga", "down": True})
    merchant = await make_merchant(world.client)
    paid = await pay(world, merchant)
    assert (paid["operator"], paid["status"]) == ("gopay", "succeeded")


async def test_no_operator_available(world: World) -> None:
    await world.sim.post("/_chaos", json={"down": True})
    merchant = await make_merchant(world.client)
    intent_id = (await create_intent(world, merchant, phone=PHONE_78)).json()["id"]
    response = await confirm(world, merchant, intent_id)
    assert response.status_code == 503
    assert (await get_intent(world, merchant, intent_id))["status"] == "created"


async def test_refund_rules_and_payout(world: World) -> None:
    merchant = await make_merchant(world.client)
    paid = await pay(world, merchant)

    async def refund(amount: int):  # type: ignore[no-untyped-def]
        raw = json.dumps({"payment_intent": paid["id"], "amount": amount}).encode()
        return await world.client.post("/v1/refunds", content=raw, headers=merchant.signed_raw(raw))

    assert (await refund(10_001)).json()["code"] == "refund_exceeds_amount"
    assert (await refund(1_000)).status_code == 201
    assert (await get_intent(world, merchant, paid["id"]))["status"] == "partially_refunded"
    empty = await world.client.post("/v1/payouts", headers=merchant.signed_raw(b""))
    assert empty.json()["code"] == "insufficient_balance"


async def test_unsigned_or_stale_refund_is_refused(world: World) -> None:
    merchant = await make_merchant(world.client)
    raw = b'{"payment_intent":"pi_x"}'
    for headers in (merchant.headers, merchant.signed_raw(raw, ts=1)):
        response = await world.client.post(
            "/v1/refunds",
            content=raw,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert response.json()["code"] == "invalid_signature"


async def test_reconciliation_settlement_payout_flow(world: World) -> None:
    merchant = await make_merchant(world.client)
    paid = await pay(world, merchant)
    day = paid["created_at"][:10]
    accepted = await world.client.post(
        "/v1/admin/reconciliations", json={"date": day}, headers=admin_headers()
    )
    assert accepted.status_code == 202
    url = f"/v1/admin/reconciliations/{day}"
    assert (await world.client.get(url, headers=admin_headers())).status_code == 200
    csv = await world.client.get(url + "?format=csv", headers=admin_headers())
    assert csv.headers["content-type"].startswith("text/csv")
    settled = await world.client.post("/v1/admin/settlements", json={}, headers=admin_headers())
    assert settled.status_code == 200
    health = await world.client.get("/v1/admin/ledger/health", headers=admin_headers())
    assert health.json()["balanced"] is True


async def test_reconciliation_path_rejects_invalid_date(world: World) -> None:
    response = await world.client.get(
        "/v1/admin/reconciliations/not-a-date", headers=admin_headers()
    )
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
