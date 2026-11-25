"""Representation publique d'un intent : jamais de champ interne, numero toujours masque."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from xaalis.payments.domain import mask_phone

INTENT_COLUMNS = (
    "id, merchant_id, livemode, amount, currency, fee, net, status, payer_phone, operator, "
    "operator_ref, amount_refunded, metadata, created_at, updated_at, expires_at, succeeded_at"
)


def iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat().replace("+00:00", "Z")


def intent_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "object": "payment_intent",
        "livemode": row["livemode"],
        "amount": row["amount"],
        "currency": row["currency"],
        "fee": row["fee"],
        "net": row["net"],
        "status": row["status"],
        "payer_phone": mask_phone(row["payer_phone"]),
        "operator": row["operator"],
        "amount_refunded": row["amount_refunded"],
        "metadata": row["metadata"] or {},
        "created_at": iso(row["created_at"]),
        "expires_at": iso(row["expires_at"]),
    }
