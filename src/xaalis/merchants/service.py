"""Creation de marchands et rotation des cles secretes (SQL dans la transaction courante)."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.config import get_settings
from xaalis.core.ids import new_id
from xaalis.merchants.keys import generate_public_key, generate_secret_key

ROTATION_GRACE_HOURS = 24


@dataclass(frozen=True, slots=True)
class IssuedKeys:
    livemode: bool
    publishable_key: str
    secret_key: str  # affichee une seule fois


@dataclass(frozen=True, slots=True)
class CreatedMerchant:
    id: str
    name: str
    keys: IssuedKeys


@dataclass(frozen=True, slots=True)
class RotatedKeys:
    keys: IssuedKeys
    previous_key_expires_at: datetime | None


async def _insert_secret_key(session: AsyncSession, merchant_id: str, livemode: bool) -> str:
    generated = generate_secret_key(livemode, get_settings().key_pepper)
    await session.execute(
        text(
            "INSERT INTO api_secret_keys (id, merchant_id, livemode, lookup, secret_hash) "
            "VALUES (:id, :m, :l, :lookup, :hash)"
        ),
        {
            "id": new_id("key"),
            "m": merchant_id,
            "l": livemode,
            "lookup": generated.lookup,
            "hash": generated.secret_hash,
        },
    )
    return generated.secret_key


async def create_merchant(session: AsyncSession, name: str) -> CreatedMerchant:
    """Cree le marchand et son environnement test (cles pk_test_ / sk_test_)."""
    merchant_id = new_id("m")
    await session.execute(
        text("INSERT INTO merchants (id, name) VALUES (:id, :name)"),
        {"id": merchant_id, "name": name},
    )
    public_key = generate_public_key(livemode=False)
    await session.execute(
        text(
            "INSERT INTO merchant_environments (merchant_id, livemode, public_key) "
            "VALUES (:m, false, :pk)"
        ),
        {"m": merchant_id, "pk": public_key},
    )
    secret_key = await _insert_secret_key(session, merchant_id, livemode=False)
    return CreatedMerchant(
        merchant_id,
        name,
        IssuedKeys(livemode=False, publishable_key=public_key, secret_key=secret_key),
    )


async def rotate_secret_key(session: AsyncSession, merchant_id: str, livemode: bool) -> RotatedKeys:
    """Emet une nouvelle cle secrete ; l'ancienne reste valide 24 h (lot 1)."""
    # Verrou sur la ligne d'environnement : deux rotations simultanees sont serialisees.
    row = (
        await session.execute(
            text(
                "SELECT public_key FROM merchant_environments "
                "WHERE merchant_id = :m AND livemode = :l FOR UPDATE"
            ),
            {"m": merchant_id, "l": livemode},
        )
    ).one()
    expiry = (
        await session.execute(
            text(
                "UPDATE api_secret_keys "
                "SET expires_at = now() + make_interval(hours => :h) "
                "WHERE merchant_id = :m AND livemode = :l "
                "AND expires_at IS NULL AND revoked_at IS NULL "
                "RETURNING expires_at"
            ),
            {"m": merchant_id, "l": livemode, "h": ROTATION_GRACE_HOURS},
        )
    ).scalar_one_or_none()
    secret_key = await _insert_secret_key(session, merchant_id, livemode)
    return RotatedKeys(
        IssuedKeys(livemode=livemode, publishable_key=row.public_key, secret_key=secret_key),
        expiry,
    )


async def create_live_environment(session: AsyncSession, merchant_id: str) -> IssuedKeys:
    """Ajoute l'environnement live (cles pk_live_ / sk_live_), totalement etanche du test."""
    from xaalis.core.errors import ProblemError

    exists = (
        await session.execute(text("SELECT 1 FROM merchants WHERE id = :m"), {"m": merchant_id})
    ).first()
    if exists is None:
        raise ProblemError(404, "not_found", "Not found", "Marchand introuvable.")
    public_key = generate_public_key(livemode=True)
    inserted = await session.execute(
        text(
            "INSERT INTO merchant_environments (merchant_id, livemode, public_key) "
            "VALUES (:m, true, :pk) ON CONFLICT DO NOTHING RETURNING merchant_id"
        ),
        {"m": merchant_id, "pk": public_key},
    )
    if inserted.first() is None:
        raise ProblemError(409, "conflict", "Already exists", "L'environnement live existe deja.")
    secret_key = await _insert_secret_key(session, merchant_id, livemode=True)
    return IssuedKeys(livemode=True, publishable_key=public_key, secret_key=secret_key)
