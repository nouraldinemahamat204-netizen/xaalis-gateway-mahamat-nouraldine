"""Schemas Pydantic des endpoints du lot 1 (extra="forbid" en entree, response_model en sortie)."""

from datetime import date as Date
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class MerchantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00]*$")


class ApiKeysOut(BaseModel):
    livemode: bool
    publishable_key: str
    secret_key: str = Field(description="Affichee une seule fois.")


class MerchantOut(BaseModel):
    id: str
    object: Literal["merchant"] = "merchant"
    name: str
    api_keys: ApiKeysOut


class RotatedKeyOut(BaseModel):
    object: Literal["api_key"] = "api_key"
    livemode: bool
    publishable_key: str
    secret_key: str = Field(description="Affichee une seule fois.")
    previous_key_expires_at: datetime | None = Field(
        description="L'ancienne cle reste valide jusqu'a cette date (24 h)."
    )


# ---------------------------------------------------------------------------
# Lots 2 a 7
# ---------------------------------------------------------------------------

NO_NUL = r"^[^\x00]*$"


class ProblemOut(BaseModel):
    """RFC 9457 (application/problem+json) + `code` stable."""

    type: str
    title: str
    status: int
    code: str
    detail: str | None = None


class IntentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: StrictInt = Field(ge=100, le=2_000_000, description="XOF entier (XG-01).")
    currency: Literal["XOF"] = Field(default="XOF", description="Devise unique (XG-02).")
    payer_phone: str = Field(pattern=r"^\+2217\d{8}$", description="E.164 senegalais (XG-03).")
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def _check_metadata(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 20:
            raise ValueError("20 cles maximum")
        for key, item in value.items():
            if not 1 <= len(key) <= 40 or len(item) > 500 or "\x00" in key + item:
                raise ValueError("cle (1-40) ou valeur (<= 500) invalide")
        return value


class IntentOut(BaseModel):
    id: str
    object: Literal["payment_intent"] = "payment_intent"
    livemode: bool
    amount: int
    currency: str
    fee: int
    net: int
    status: str
    payer_phone: str
    operator: str | None
    amount_refunded: int
    metadata: dict[str, str]
    created_at: datetime
    expires_at: datetime


class IntentList(BaseModel):
    object: Literal["list"] = "list"
    data: list[IntentOut]
    has_more: bool


class RefundCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_intent: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    amount: StrictInt | None = Field(default=None, ge=1, le=2_000_000)
    reason: str | None = Field(default=None, max_length=200, pattern=NO_NUL)


class RefundOut(BaseModel):
    id: str
    object: Literal["refund"] = "refund"
    payment_intent: str
    amount: int
    currency: str
    status: str
    reason: str | None
    livemode: bool
    created_at: datetime


class BalanceOut(BaseModel):
    object: Literal["balance"] = "balance"
    livemode: bool
    currency: str = "XOF"
    pending: int
    available: int
    paid_out: int


class PayoutOut(BaseModel):
    id: str
    object: Literal["payout"] = "payout"
    amount: int
    currency: str
    status: str
    livemode: bool
    created_at: datetime


class WebhookEndpointCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://[^\x00\s]+$")
    events: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("events")
    @classmethod
    def _check_events(cls, value: list[str]) -> list[str]:
        from xaalis.webhooks.outbox import EVENT_TYPES

        unknown = sorted(set(value) - set(EVENT_TYPES))
        if unknown:
            raise ValueError(f"evenements inconnus : {unknown}")
        return value


class WebhookEndpointOut(BaseModel):
    id: str
    object: Literal["webhook_endpoint"] = "webhook_endpoint"
    url: str
    events: list[str]
    livemode: bool
    secret: str = Field(description="Secret de signature, affiche une seule fois.")
    created_at: datetime


class WebhookDeliveryOut(BaseModel):
    endpoint_id: str
    status: str
    attempts: int
    next_attempt_at: datetime
    last_status_code: int | None
    last_error: str | None


class WebhookEventOut(BaseModel):
    id: str
    object: Literal["event"] = "event"
    type: str
    livemode: bool
    created_at: datetime
    payload: dict[str, Any]
    deliveries: list[WebhookDeliveryOut]


class ReplayOut(BaseModel):
    id: str
    status: Literal["queued"] = "queued"


def _date_must_be_text(value: object) -> object:
    """Le contrat annonce une chaine AAAA-MM-JJ : un nombre (timestamp) est refuse."""
    if value is not None and not isinstance(value, str | Date):
        raise ValueError("date AAAA-MM-JJ attendue")
    return value


class ReconciliationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date
    statements: dict[str, str] | None = Field(
        default=None, description="CSV fournis a la place des releves du simulateur."
    )

    _text_date = field_validator("date", mode="before")(_date_must_be_text)


class SettlementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date | None = Field(default=None, description="Jour de reglement ; defaut : aujourd'hui.")

    _text_date = field_validator("date", mode="before")(_date_must_be_text)


class ReconciliationAccepted(BaseModel):
    date: Date
    status: str


class DiscrepancyOut(BaseModel):
    kind: str
    operator: str
    intent_id: str | None
    operator_ref: str | None
    ledger_amount: int | None
    statement_amount: int | None
    detail: str | None


class ReconciliationReport(BaseModel):
    date: Date
    status: str
    summary: dict[str, int]
    error: str | None
    discrepancies: list[DiscrepancyOut]


class LedgerHealthOut(BaseModel):
    balanced: bool
    total: int
    unbalanced_tx: int
    entries: int
    transactions: int
