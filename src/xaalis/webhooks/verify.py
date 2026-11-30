"""Verification cote marchand d'un webhook Xaalis (utilisee par merchant-demo et documentee).

En-tete : X-Xaalis-Signature: t=<timestamp>,v1=<hmac_sha256_hex(secret, "<t>.<corps brut>")>
"""

import hashlib
import hmac
import time


def verify_webhook(
    secret: str, body: bytes, header: str | None, *, tolerance: int = 300, now: int | None = None
) -> bool:
    if not header:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    timestamp, signature = parts.get("t", ""), parts.get("v1", "")
    if not timestamp.isdigit() or not signature:
        return False
    current = int(time.time()) if now is None else now
    if abs(current - int(timestamp)) > tolerance:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return hmac.compare_digest(expected.hexdigest(), signature)
