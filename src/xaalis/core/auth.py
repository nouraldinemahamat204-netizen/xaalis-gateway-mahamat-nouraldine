"""Authentification : cles secretes Bearer (marchands) et JWT (administrateurs)."""

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.config import get_settings
from xaalis.core.db import get_session
from xaalis.core.errors import ProblemError
from xaalis.core.ratelimit import enforce_rate_limit
from xaalis.merchants.keys import hash_secret, parse_public_key, parse_secret_key

bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]

_UNKNOWN_HASH = "0" * 64  # comparee quand la cle n'existe pas : meme temps de calcul


@dataclass(frozen=True, slots=True)
class Principal:
    merchant_id: str
    livemode: bool
    key_id: str
    is_secret: bool = True


def _invalid_key() -> ProblemError:
    return ProblemError(
        401,
        "invalid_api_key",
        "Invalid API key",
        "Cle d'API absente, invalide ou expiree.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def authenticate(
    credentials: Credentials, session: Annotated[AsyncSession, Depends(get_session)]
) -> Principal:
    """Authentifie un appel serveur a serveur par `Authorization: Bearer sk_...`."""
    if credentials is None:
        raise _invalid_key()
    token = credentials.credentials
    parsed = parse_secret_key(token)
    if parsed is None:
        raise _invalid_key()
    livemode, lookup = parsed
    row = (
        await session.execute(
            text(
                "SELECT id, merchant_id, livemode, secret_hash, "
                "(expires_at IS NULL OR expires_at > now()) AS active "
                "FROM api_secret_keys WHERE lookup = :lookup AND revoked_at IS NULL"
            ),
            {"lookup": lookup},
        )
    ).first()
    expected = hash_secret(token, get_settings().key_pepper)
    stored = row.secret_hash if row is not None else _UNKNOWN_HASH
    matches = hmac.compare_digest(stored, expected)  # comparaison en temps constant (API2)
    if row is None or not matches or not row.active or row.livemode != livemode:
        raise _invalid_key()
    await enforce_rate_limit(f"key:{row.id}", get_settings().rate_limit_key_per_minute)
    return Principal(merchant_id=row.merchant_id, livemode=row.livemode, key_id=row.id)


async def authenticate_any(
    credentials: Credentials, session: Annotated[AsyncSession, Depends(get_session)]
) -> Principal:
    """Accepte une cle secrete (sk_) OU publique (pk_) : lecture d'un intent par la page de paiement."""
    if credentials is not None and credentials.credentials.startswith("pk_"):
        token = credentials.credentials
        livemode = parse_public_key(token)
        if livemode is None:
            raise _invalid_key()
        row = (
            await session.execute(
                text(
                    "SELECT merchant_id, livemode FROM merchant_environments WHERE public_key = :pk"
                ),
                {"pk": token},
            )
        ).first()
        if row is None or row.livemode != livemode:
            raise _invalid_key()
        await enforce_rate_limit(f"pk:{token}", get_settings().rate_limit_key_per_minute)
        return Principal(
            merchant_id=row.merchant_id, livemode=row.livemode, key_id="public", is_secret=False
        )
    return await authenticate(credentials, session)


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    subject: str


def create_admin_token(subject: str = "admin", ttl_seconds: int = 12 * 3600) -> str:
    now = int(time.time())
    claims = {"sub": subject, "role": "admin", "iat": now, "exp": now + ttl_seconds}
    return jwt.encode(claims, get_settings().jwt_secret, algorithm="HS256")


async def require_admin(credentials: Credentials) -> AdminPrincipal:
    """JWT HS256 avec role `admin` (consultation des marchands, rapprochement...)."""
    if credentials is None:
        raise ProblemError(
            401,
            "invalid_token",
            "Authentication required",
            "Jeton administrateur absent.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        claims = jwt.decode(
            credentials.credentials,
            get_settings().jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise ProblemError(
            401,
            "invalid_token",
            "Invalid token",
            "Jeton administrateur invalide ou expire.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if claims.get("role") != "admin":
        raise ProblemError(403, "forbidden", "Forbidden", "Role administrateur requis.")
    return AdminPrincipal(subject=str(claims["sub"]))


def compute_signature(secret_key: str, timestamp: str, body: bytes) -> str:
    """Signature des endpoints sensibles : HMAC-SHA256(cle secrete, "<timestamp>.<corps>")."""
    message = timestamp.encode() + b"." + body
    return hmac.new(secret_key.encode(), message, hashlib.sha256).hexdigest()


def _bad_signature(detail: str) -> ProblemError:
    return ProblemError(401, "invalid_signature", "Invalid signature", detail)


async def require_signature(
    request: Request,
    principal: Annotated[Principal, Depends(authenticate)],
    credentials: Credentials,
    timestamp: Annotated[str | None, Header(alias="X-Xaalis-Timestamp")] = None,
    signature: Annotated[str | None, Header(alias="X-Xaalis-Signature")] = None,
) -> None:
    """Signature HMAC obligatoire (remboursement, virement) : tolerance de 300 s."""
    if credentials is None or timestamp is None or signature is None:
        raise _bad_signature("En-tetes X-Xaalis-Timestamp et X-Xaalis-Signature requis.")
    if not timestamp.isdigit() or len(timestamp) > 12:
        raise _bad_signature("Horodatage invalide.")
    tolerance = get_settings().signature_tolerance_seconds
    if abs(time.time() - int(timestamp)) > tolerance:
        raise _bad_signature(f"Horodatage hors tolerance ({tolerance} s).")
    expected = compute_signature(credentials.credentials, timestamp, await request.body())
    received = signature.removeprefix("sha256=")
    if not hmac.compare_digest(expected, received):
        raise _bad_signature("Signature incorrecte.")
