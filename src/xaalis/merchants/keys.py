"""Generation, analyse et hachage des cles d'API (domaine pur, sans base de donnees).

Format : ``sk_test_<lookup>_<secret>`` / ``pk_test_<aleatoire>`` (``live`` en production).
- ``lookup`` : 8 hex, non secret, sert uniquement a retrouver la ligne.
- l'empreinte stockee est HMAC-SHA256(pepper, cle complete) : sans le pepper (variable
  d'environnement), une fuite de la base ne permet pas de tester des cles.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

LOOKUP_HEX_LEN = 8


@dataclass(frozen=True, slots=True)
class GeneratedSecretKey:
    secret_key: str
    lookup: str
    secret_hash: str


def env_name(livemode: bool) -> str:
    return "live" if livemode else "test"


def hash_secret(secret_key: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), secret_key.encode(), hashlib.sha256).hexdigest()


def generate_secret_key(livemode: bool, pepper: str) -> GeneratedSecretKey:
    lookup = secrets.token_hex(LOOKUP_HEX_LEN // 2)
    secret_key = f"sk_{env_name(livemode)}_{lookup}_{secrets.token_urlsafe(32)}"
    return GeneratedSecretKey(secret_key, lookup, hash_secret(secret_key, pepper))


def generate_public_key(livemode: bool) -> str:
    return f"pk_{env_name(livemode)}_{secrets.token_urlsafe(18)}"


def parse_public_key(token: str) -> bool | None:
    """Retourne livemode si le jeton a la forme d'une cle publique, sinon None."""
    for livemode in (False, True):
        if token.startswith(f"pk_{env_name(livemode)}_") and len(token) > 8:
            return livemode
    return None


def parse_secret_key(token: str) -> tuple[bool, str] | None:
    """Retourne (livemode, lookup) si le format est valide, sinon None."""
    for livemode in (False, True):
        prefix = f"sk_{env_name(livemode)}_"
        if token.startswith(prefix):
            lookup, sep, secret = token[len(prefix) :].partition("_")
            valid_lookup = len(lookup) == LOOKUP_HEX_LEN and all(
                c in "0123456789abcdef" for c in lookup
            )
            if sep and secret and valid_lookup:
                return livemode, lookup
            return None
    return None
