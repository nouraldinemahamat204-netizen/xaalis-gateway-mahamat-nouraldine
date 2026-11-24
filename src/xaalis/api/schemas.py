"""Schemas Pydantic des endpoints du lot 1 (extra="forbid" en entree, response_model en sortie)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MerchantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)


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
