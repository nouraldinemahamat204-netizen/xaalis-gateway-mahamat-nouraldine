"""Types et reponses communes aux routes."""

from typing import Annotated, Any

from fastapi import Header, Path

from xaalis.api.schemas import IntentOut, ProblemOut
from xaalis.payments.serializers import intent_dict

IDENT = r"^[A-Za-z0-9_\-]+$"

IdemKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        pattern=r"^[\x21-\x7e]+$",
        description="Rejoue la reponse initiale si la meme cle et le meme corps sont renvoyes.",
    ),
]
ObjectId = Annotated[str, Path(min_length=1, max_length=64, pattern=IDENT)]

PROBLEMS: dict[int | str, dict[str, Any]] = {
    "default": {"model": ProblemOut, "description": "Erreur au format RFC 9457"}
}


def intent_out(row: Any) -> IntentOut:
    return IntentOut.model_validate(intent_dict(row))
