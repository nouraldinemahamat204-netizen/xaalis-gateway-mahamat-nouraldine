"""Fonctions utilitaires des tests (creation de marchands, paiements, signatures)."""

import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from operators_sim import main as sim_main
from tests.conftest import World
from xaalis.core.auth import compute_signature, create_admin_token

PHONE_77 = "+221771234512"  # gopay (0,9 %) ou ndiaga (0,8 %) -> ndiaga, le moins cher
PHONE_78 = "+221781234512"  # gopay uniquement
PHONE_76 = "+221761234512"  # teranga uniquement
PHONE_75 = "+221751234512"  # ndiaga uniquement


def admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_admin_token()}"}


@dataclass
class Merchant:
    id: str
    secret_key: str
    public_key: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.secret_key}"}

    def signed(
        self, body: dict[str, Any] | None = None, *, key: str | None = None
    ) -> dict[str, str]:
        raw = json.dumps(body, separators=(",", ":")).encode() if body is not None else b""
        return self.signed_raw(raw, key=key)

    def signed_raw(
        self, raw: bytes, *, key: str | None = None, ts: int | None = None
    ) -> dict[str, str]:
        timestamp = str(int(time.time()) if ts is None else ts)
        headers = {
            **self.headers,
            "X-Xaalis-Timestamp": timestamp,
            "X-Xaalis-Signature": compute_signature(self.secret_key, timestamp, raw),
            "Content-Type": "application/json",
        }
        if key:
            headers["Idempotency-Key"] = key
        return headers


async def make_merchant(client: httpx.AsyncClient, name: str = "Boutique Test") -> Merchant:
    response = await client.post(
        "/v1/admin/merchants", json={"name": name}, headers=admin_headers()
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return Merchant(
        id=body["id"],
        secret_key=body["api_keys"]["secret_key"],
        public_key=body["api_keys"]["publishable_key"],
    )


async def make_live_merchant(client: httpx.AsyncClient) -> Merchant:
    merchant = await make_merchant(client, "Boutique Live")
    response = await client.post(
        f"/v1/admin/merchants/{merchant.id}/live-environment", headers=admin_headers()
    )
    assert response.status_code == 201, response.text
    keys = response.json()
    return Merchant(
        id=merchant.id, secret_key=keys["secret_key"], public_key=keys["publishable_key"]
    )


async def create_intent(
    world: World,
    merchant: Merchant,
    amount: int = 10_000,
    phone: str = PHONE_77,
    *,
    key: str | None = None,
    metadata: dict[str, str] | None = None,
) -> httpx.Response:
    headers = dict(merchant.headers)
    if key:
        headers["Idempotency-Key"] = key
    body: dict[str, Any] = {"amount": amount, "currency": "XOF", "payer_phone": phone}
    if metadata is not None:
        body["metadata"] = metadata
    return await world.client.post("/v1/payment-intents", json=body, headers=headers)


async def confirm(world: World, merchant: Merchant, intent_id: str) -> httpx.Response:
    return await world.client.post(
        f"/v1/payment-intents/{intent_id}/confirm", headers=merchant.headers
    )


async def get_intent(world: World, merchant: Merchant, intent_id: str) -> dict[str, Any]:
    response = await world.client.get(f"/v1/payment-intents/{intent_id}", headers=merchant.headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def pay(
    world: World, merchant: Merchant, amount: int = 10_000, phone: str = PHONE_77
) -> dict[str, Any]:
    """created -> processing -> (callback du simulateur) -> succeeded."""
    created = await create_intent(world, merchant, amount, phone)
    assert created.status_code == 201, created.text
    intent_id = created.json()["id"]
    confirmed = await confirm(world, merchant, intent_id)
    assert confirmed.status_code == 202, confirmed.text
    await sim_main.drain()
    return await get_intent(world, merchant, intent_id)
