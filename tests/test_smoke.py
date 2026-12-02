from tests.conftest import World
from tests.helpers import admin_headers, make_merchant, pay


async def test_end_to_end_payment_succeeds_and_ledger_is_balanced(world: World) -> None:
    merchant = await make_merchant(world.client)
    intent = await pay(world, merchant, 10_000)
    assert intent["status"] == "succeeded"
    assert intent["operator"] == "ndiaga"
    assert intent["fee"] == 180 and intent["net"] == 9_820
    assert intent["payer_phone"] == "+221 77 *** ** 12"
    balance = await world.client.get("/v1/balance", headers=merchant.headers)
    assert balance.json()["pending"] == 9_820
    health = await world.client.get("/v1/admin/ledger/health", headers=admin_headers())
    assert health.json()["balanced"] is True
