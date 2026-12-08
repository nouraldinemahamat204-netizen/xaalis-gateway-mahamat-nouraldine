"""Protection SSRF (API7) : en live, une URL de webhook ne doit jamais viser le reseau interne."""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from xaalis.core.errors import ProblemError

_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp")


def _forbidden(detail: str) -> ProblemError:
    return ProblemError(422, "invalid_webhook_url", "Invalid webhook URL", detail)


def is_blocked_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # `not is_global` couvre aussi le CGNAT 100.64.0.0/10, que `is_private` laisse passer.
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def parse_url(url: str) -> tuple[str, str]:
    """Retourne (schema, hote) ou leve 422. Refuse les identifiants dans l'URL."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port  # leve ValueError si le port est invalide
    except ValueError:
        raise _forbidden("URL invalide.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise _forbidden("Seuls http(s) sont acceptes.")
    if parts.username or parts.password:
        raise _forbidden("Les identifiants dans l'URL sont interdits.")
    return parts.scheme, host.lower()


async def validate_webhook_url(url: str, *, livemode: bool) -> None:
    """En test, tout hote est accepte (le marchand de demo vit sur le reseau Docker). En live :
    https obligatoire, pas de localhost, pas d'IP privee, et TOUTES les adresses resolues du nom
    doivent etre publiques (protege aussi contre un nom DNS qui pointe vers une IP interne)."""
    scheme, host = parse_url(url)
    if not livemode:
        return
    if scheme != "https":
        raise _forbidden("https est obligatoire en live.")
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise _forbidden("Hote interne interdit.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if is_blocked_ip(str(literal)):
            raise _forbidden("Adresse IP privee ou reservee interdite.")
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        raise _forbidden("Le nom d'hote ne peut pas etre resolu.") from None
    if not infos or any(is_blocked_ip(str(info[4][0])) for info in infos):
        raise _forbidden("Le nom d'hote pointe vers une adresse interne.")
