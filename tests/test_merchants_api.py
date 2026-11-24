"""Lot 1 : marchands, cles d'API, rotation, auth Bearer/JWT, erreurs RFC 9457."""

import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from sqlalchemy import text

from xaalis.admin_token import main as admin_token_main
from xaalis.core.auth import create_admin_token
from xaalis.core.config import get_settings
from xaalis.core.db import get_sessionmaker
from xaalis.main import app


@pytest.fixture
async def client(database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    assert database_url
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_admin_token()}"}


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def make_merchant(client: httpx.AsyncClient, name: str = "Boutique Test") -> dict[str, Any]:
    response = await client.post(
        "/v1/admin/merchants", json={"name": name}, headers=admin_headers()
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def assert_problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    body: dict[str, Any] = response.json()
    assert body["status"] == status
    assert body["code"] == code
    assert {"type", "title", "status", "code"} <= body.keys()
    return body


async def test_lot1_merchant_creation_requires_admin(client: httpx.AsyncClient) -> None:
    payload = {"name": "X"}
    assert_problem(await client.post("/v1/admin/merchants", json=payload), 401, "invalid_token")

    bad = await client.post(
        "/v1/admin/merchants", json=payload, headers={"Authorization": "Bearer pas-un-jwt"}
    )
    assert_problem(bad, 401, "invalid_token")

    claims = {"sub": "u", "role": "merchant", "exp": int(time.time()) + 60}
    token = jwt.encode(claims, get_settings().jwt_secret, algorithm="HS256")
    forbidden = await client.post(
        "/v1/admin/merchants", json=payload, headers={"Authorization": f"Bearer {token}"}
    )
    assert_problem(forbidden, 403, "forbidden")


async def test_lot1_merchant_creation_returns_test_keys(client: httpx.AsyncClient) -> None:
    merchant = await make_merchant(client)
    assert merchant["id"].startswith("m_")
    assert merchant["object"] == "merchant"
    keys = merchant["api_keys"]
    assert keys["livemode"] is False
    assert keys["publishable_key"].startswith("pk_test_")
    assert keys["secret_key"].startswith("sk_test_")


async def test_api2_secret_key_is_never_stored_in_clear(client: httpx.AsyncClient) -> None:
    merchant = await make_merchant(client)
    secret = merchant["api_keys"]["secret_key"]
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    text("SELECT to_jsonb(k)::text FROM api_secret_keys k WHERE merchant_id = :m"),
                    {"m": merchant["id"]},
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1
    assert secret not in rows[0]


async def test_api2_rotation_keeps_old_key_valid_24h_then_rejects(
    client: httpx.AsyncClient,
) -> None:
    merchant = await make_merchant(client)
    old_key = merchant["api_keys"]["secret_key"]

    rotation = await client.post("/v1/api-keys/rotate", headers=bearer(old_key))
    assert rotation.status_code == 201, rotation.text
    body = rotation.json()
    new_key = body["secret_key"]
    assert new_key != old_key and new_key.startswith("sk_test_")
    assert body["publishable_key"] == merchant["api_keys"]["publishable_key"]
    expires = datetime.fromisoformat(body["previous_key_expires_at"])
    delta = expires - datetime.now(UTC)
    assert timedelta(hours=23, minutes=58) < delta < timedelta(hours=24, minutes=1)

    # Pendant 24 h, l'ancienne et la nouvelle cle fonctionnent.
    assert (await client.post("/v1/api-keys/rotate", headers=bearer(old_key))).status_code == 201
    assert (await client.post("/v1/api-keys/rotate", headers=bearer(new_key))).status_code == 201

    # Apres expiration de l'ancienne cle (on simule le passage du temps), elle est refusee.
    async with get_sessionmaker()() as session:
        await session.execute(
            text(
                "UPDATE api_secret_keys SET expires_at = now() - interval '1 second' "
                "WHERE merchant_id = :m AND expires_at IS NOT NULL"
            ),
            {"m": merchant["id"]},
        )
        await session.commit()
    assert_problem(
        await client.post("/v1/api-keys/rotate", headers=bearer(old_key)), 401, "invalid_api_key"
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer sk_test_zzzz"},
        {"Authorization": "Bearer sk_test_deadbeef_pasunevraiecle"},
    ],
)
async def test_api2_invalid_keys_are_rejected(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await client.post("/v1/api-keys/rotate", headers=headers)
    body = assert_problem(response, 401, "invalid_api_key")
    assert response.headers["www-authenticate"] == "Bearer"
    assert "detail" in body


async def test_api2_live_prefix_does_not_open_a_test_key(client: httpx.AsyncClient) -> None:
    merchant = await make_merchant(client)
    forged = merchant["api_keys"]["secret_key"].replace("sk_test_", "sk_live_", 1)
    response = await client.post("/v1/api-keys/rotate", headers=bearer(forged))
    assert_problem(response, 401, "invalid_api_key")


async def test_api3_unknown_fields_are_forbidden_and_inputs_not_echoed(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/v1/admin/merchants",
        json={"name": "ok", "role": "admin-secret-value"},
        headers=admin_headers(),
    )
    body = assert_problem(response, 422, "validation_error")
    assert "admin-secret-value" not in response.text
    assert body["errors"]


async def test_problem_details_for_unknown_route(client: httpx.AsyncClient) -> None:
    assert_problem(await client.get("/v1/nexiste-pas"), 404, "not_found")


async def test_openapi_documents_bearer_security(client: httpx.AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()
    assert "/v1/admin/merchants" in schema["paths"]
    assert "/v1/api-keys/rotate" in schema["paths"]
    assert "HTTPBearer" in schema["components"]["securitySchemes"]


def test_admin_token_cli_prints_a_valid_admin_jwt(capsys: pytest.CaptureFixture[str]) -> None:
    admin_token_main()
    token = capsys.readouterr().out.strip()
    claims = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    assert claims["role"] == "admin"
