"""Client HTTP sortant vers les operateurs : timeout, nouvelle tentative, classification des echecs.

Un echec est soit DEFINITIF (l'operateur n'a rien accepte : connexion impossible, 503, 4xx) : on
peut basculer sur un autre operateur sans risque de double debit ; soit INCERTAIN (timeout de
lecture...) : le payeur a peut-etre ete debite, on ne bascule donc PAS (ADR 0004).
"""

import httpx

from xaalis.core.config import get_settings
from xaalis.core.logging import request_id_var

MAX_ATTEMPTS = 2


class OperatorRejectedError(Exception):
    """Refus definitif : rien n'a ete debite."""


class OperatorUncertainError(Exception):
    """Issue inconnue : un debit a pu avoir lieu."""


_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            base_url=get_settings().operators_url, timeout=httpx.Timeout(3.0, connect=1.0)
        )
    return _client


def set_http_client(client: httpx.AsyncClient | None) -> None:
    """Injection (tests) ; None restaure le client par defaut."""
    global _client
    _client = client


async def initiate_payment(operator: str, *, reference: str, amount: int, payer_phone: str) -> str:
    """Lance le debit chez l'operateur. `reference` (id de l'intent) rend l'appel idempotent
    cote operateur : rejouer ne debite pas deux fois. Retourne la reference operateur."""
    payload = {
        "reference": reference,
        "amount": amount,
        "payer_phone": payer_phone,
        "callback_url": f"{get_settings().operators_callback_base}/v1/operators/{operator}/callback",
    }
    client = get_http_client()
    request_id = request_id_var.get()
    headers = {"X-Request-Id": request_id} if request_id else {}
    last_error: Exception | None = None
    for _ in range(MAX_ATTEMPTS):
        try:
            response = await client.post(f"/{operator}/payments", json=payload, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_error = exc  # jamais connecte : definitif, on peut reessayer
            continue
        except httpx.TransportError as exc:
            raise OperatorUncertainError(f"{operator}: {type(exc).__name__}") from exc
        if response.status_code == 503:
            last_error = OperatorRejectedError(f"{operator}: 503")
            continue
        if response.status_code in (200, 202):
            return str(response.json()["operator_ref"])
        if 400 <= response.status_code < 500:
            raise OperatorRejectedError(f"{operator}: HTTP {response.status_code}")
        raise OperatorUncertainError(f"{operator}: HTTP {response.status_code}")
    raise OperatorRejectedError(f"{operator}: indisponible") from last_error
