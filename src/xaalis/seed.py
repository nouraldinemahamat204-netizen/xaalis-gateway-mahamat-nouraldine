"""Jeu de donnees de demonstration (idempotent), applique par le service `migrate`.

Cree un marchand « Boutique Demo » en environnement TEST avec des cles connues (valeurs de demo
sans aucune valeur reelle) et un webhook vers le service `merchant-demo`.
"""

import asyncio

from sqlalchemy import text

from xaalis.core.config import get_settings
from xaalis.core.db import get_sessionmaker
from xaalis.merchants.keys import hash_secret, parse_secret_key

DEMO_MERCHANT_ID = "m_DEMO000000000000000000000"


async def seed() -> None:
    settings = get_settings()
    parsed = parse_secret_key(settings.demo_secret_key)
    if parsed is None or parsed[0]:
        raise SystemExit("DEMO_SECRET_KEY doit etre une cle sk_test_ valide")
    async with get_sessionmaker()() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO merchants (id, name) VALUES (:id, 'Boutique Demo') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": DEMO_MERCHANT_ID},
        )
        await session.execute(
            text(
                "INSERT INTO merchant_environments (merchant_id, livemode, public_key) "
                "VALUES (:m, false, :pk) ON CONFLICT DO NOTHING"
            ),
            {"m": DEMO_MERCHANT_ID, "pk": settings.demo_publishable_key},
        )
        await session.execute(
            text(
                "INSERT INTO api_secret_keys (id, merchant_id, livemode, lookup, secret_hash) "
                "VALUES ('key_DEMO', :m, false, :lookup, :hash) ON CONFLICT DO NOTHING"
            ),
            {
                "m": DEMO_MERCHANT_ID,
                "lookup": parsed[1],
                "hash": hash_secret(settings.demo_secret_key, settings.key_pepper),
            },
        )
        await session.execute(
            text(
                "INSERT INTO webhook_endpoints (id, merchant_id, livemode, url, secret) "
                "VALUES ('we_DEMO', :m, false, :url, :secret) ON CONFLICT DO NOTHING"
            ),
            {
                "m": DEMO_MERCHANT_ID,
                "url": settings.demo_webhook_url,
                "secret": settings.demo_webhook_secret,
            },
        )
    print(f"seed ok : marchand {DEMO_MERCHANT_ID}, cle {settings.demo_secret_key}")  # noqa: T201


if __name__ == "__main__":
    asyncio.run(seed())
