"""Authentification : cles secretes Bearer (marchands) et JWT (administrateurs)."""

import hmac
import time
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.config import get_settings
from xaalis.core.db import get_session
from xaalis.core.errors import ProblemError
from xaalis.merchants.keys import hash_secret, parse_secret_key

bearer_scheme = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]

_UNKNOWN_HASH = "0" * 64  # comparee quand la cle n'existe pas : meme temps de calcul


@dataclass(frozen=True, slots=True)
class Principal:
    merchant_id: str
    livemode: bool
    key_id: str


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
    return Principal(merchant_id=row.merchant_id, livemode=row.livemode, key_id=row.id)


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
