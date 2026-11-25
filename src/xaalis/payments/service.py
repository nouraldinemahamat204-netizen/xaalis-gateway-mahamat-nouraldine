"""Cycle de vie d'un intent : creation, confirmation (routage + bascule), annulation, callbacks
des operateurs, expiration. Toutes les transitions passent par `transition()` (table unique)."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.config import get_settings
from xaalis.core.errors import ProblemError
from xaalis.core.ids import new_id
from xaalis.core.ratelimit import enforce_rate_limit
from xaalis.ledger.accounts import account
from xaalis.ledger.service import Entry, post_transaction
from xaalis.payments.breaker import get_breaker
from xaalis.payments.fees import commission
from xaalis.payments.operator_client import (
    OperatorRejectedError,
    initiate_payment,
)
from xaalis.payments.routing import eligible_operators, rank_operators
from xaalis.payments.serializers import INTENT_COLUMNS, intent_dict
from xaalis.payments.state_machine import Event, InvalidTransitionError, Status, next_status
from xaalis.webhooks.outbox import emit_event

log = structlog.get_logger()

MAX_PROCESSING_PER_PAYER = 3  # XG-14
SUCCESS_WINDOW = "5 minutes"


def invalid_transition(status: str, detail: str | None = None) -> ProblemError:
    return ProblemError(
        409,
        "invalid_transition",
        "Invalid transition",
        detail or f"Cette action est impossible pour un intent au statut '{status}'.",
    )


def not_found(what: str = "payment_intent") -> ProblemError:
    return ProblemError(404, "not_found", "Not found", f"Ressource introuvable ({what}).")


async def find_intent(
    session: AsyncSession,
    merchant_id: str,
    livemode: bool,
    intent_id: str,
    *,
    for_update: bool = False,
) -> Mapping[str, Any]:
    """BOLA / XG-12 : le filtre marchand + environnement est dans la requete, donc un intent
    d'un autre marchand ou d'un autre environnement est simplement introuvable (404)."""
    suffix = " FOR UPDATE" if for_update else ""
    row = (
        (
            await session.execute(
                text(
                    f"SELECT {INTENT_COLUMNS} FROM payment_intents "  # noqa: S608
                    f"WHERE id = :id AND merchant_id = :m AND livemode = :l{suffix}"
                ),
                {"id": intent_id, "m": merchant_id, "l": livemode},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise not_found()
    return dict(row)


async def record_event(
    session: AsyncSession,
    intent_id: str,
    old_status: str | None,
    new_status: str,
    cause: str,
    actor: str,
) -> None:
    await session.execute(
        text(
            "INSERT INTO payment_events (intent_id, old_status, new_status, cause, actor) "
            "VALUES (:i, :o, :n, :c, :a)"
        ),
        {"i": intent_id, "o": old_status, "n": new_status, "c": cause, "a": actor},
    )


async def transition(
    session: AsyncSession,
    row: Mapping[str, Any],
    event: Event,
    *,
    cause: str,
    actor: str,
    extra_sets: str = "",
    params: dict[str, Any] | None = None,
) -> Mapping[str, Any]:
    """Applique UNE transition via la table de transitions, la historise (payment_events).
    `extra_sets` est un fragment SQL constant ecrit par l'appelant (jamais une entree externe)."""
    try:
        new_status = next_status(Status(row["status"]), event)
    except InvalidTransitionError:
        raise invalid_transition(row["status"]) from None
    sets = "status = :new_status, updated_at = now()"
    if extra_sets:
        sets += ", " + extra_sets
    updated = (
        (
            await session.execute(
                text(
                    f"UPDATE payment_intents SET {sets} WHERE id = :id "  # noqa: S608
                    f"RETURNING {INTENT_COLUMNS}"
                ),
                {"id": row["id"], "new_status": new_status.value, **(params or {})},
            )
        )
        .mappings()
        .one()
    )
    await record_event(session, row["id"], row["status"], new_status.value, cause, actor)
    return dict(updated)


async def create_intent(
    session: AsyncSession,
    *,
    merchant_id: str,
    livemode: bool,
    amount: int,
    payer_phone: str,
    metadata: dict[str, str],
) -> Mapping[str, Any]:
    settings = get_settings()
    await enforce_rate_limit(f"payer:{payer_phone}", settings.rate_limit_payer_per_minute)
    fee = commission(amount)
    intent_id = new_id("pi")
    row = (
        (
            await session.execute(
                text(
                    "INSERT INTO payment_intents (id, merchant_id, livemode, amount, currency, "
                    "fee, net, status, payer_phone, metadata, expires_at) "
                    "VALUES (:id, :m, :l, :amount, 'XOF', :fee, :net, 'created', :phone, "
                    "CAST(:meta AS jsonb), now() + CAST(:ttl AS integer) * interval '1 second') "
                    f"RETURNING {INTENT_COLUMNS}"  # noqa: S608
                ),
                {
                    "id": intent_id,
                    "m": merchant_id,
                    "l": livemode,
                    "amount": amount,
                    "fee": fee,
                    "net": amount - fee,
                    "phone": payer_phone,
                    "meta": json.dumps(metadata),
                    "ttl": settings.intent_ttl_seconds,
                },
            )
        )
        .mappings()
        .one()
    )
    await record_event(session, intent_id, None, "created", "created", f"merchant:{merchant_id}")
    return dict(row)


async def list_intents(
    session: AsyncSession,
    *,
    merchant_id: str,
    livemode: bool,
    status: str | None,
    limit: int,
    starting_after: str | None,
) -> tuple[list[Mapping[str, Any]], bool]:
    conditions = ["merchant_id = :m", "livemode = :l"]
    params: dict[str, Any] = {"m": merchant_id, "l": livemode, "n": limit + 1}
    if status is not None:
        conditions.append("status = :s")
        params["s"] = status
    if starting_after is not None:
        conditions.append("id < :after")
        params["after"] = starting_after
    rows = (
        (
            await session.execute(
                text(
                    f"SELECT {INTENT_COLUMNS} FROM payment_intents "  # noqa: S608
                    f"WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT :n"
                ),
                params,
            )
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows[:limit]], len(rows) > limit


async def cancel_intent(
    session: AsyncSession, *, merchant_id: str, livemode: bool, intent_id: str
) -> Mapping[str, Any]:
    row = await find_intent(session, merchant_id, livemode, intent_id, for_update=True)
    updated = await transition(
        session, row, Event.CANCEL, cause="merchant_cancel", actor=f"merchant:{merchant_id}"
    )
    await emit_event(
        session,
        merchant_id=merchant_id,
        livemode=livemode,
        event_type="payment.canceled",
        data={"object": intent_dict(updated)},
    )
    return updated


async def recent_success_rates(session: AsyncSession) -> dict[str, Fraction]:
    """Taux de succes par operateur sur les 5 dernieres minutes (departage a cout egal, XG-06)."""
    rows = await session.execute(
        text(
            "SELECT operator, count(*) FILTER (WHERE status = 'success') AS ok, count(*) AS total "
            "FROM operator_callbacks "
            f"WHERE received_at > now() - interval '{SUCCESS_WINDOW}' GROUP BY operator"  # noqa: S608
        )
    )
    return {r.operator: Fraction(r.ok, r.total) for r in rows if r.total}


async def confirm_intent(
    session: AsyncSession, *, merchant_id: str, livemode: bool, intent_id: str
) -> Mapping[str, Any]:
    row = await find_intent(session, merchant_id, livemode, intent_id, for_update=True)
    try:
        next_status(Status(row["status"]), Event.CONFIRM)
    except InvalidTransitionError:
        raise invalid_transition(row["status"]) from None
    if row["expires_at"] <= datetime.now(UTC):
        raise invalid_transition(row["status"], "Cet intent a expire.")

    # XG-14 : un verrou consultatif par payeur serialise le comptage des paiements en cours.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:p))"), {"p": row["payer_phone"]}
    )
    processing = (
        await session.execute(
            text(
                "SELECT count(*) FROM payment_intents "
                "WHERE payer_phone = :p AND status = 'processing'"
            ),
            {"p": row["payer_phone"]},
        )
    ).scalar_one()
    if processing >= MAX_PROCESSING_PER_PAYER:
        raise ProblemError(
            429,
            "rate_limited",
            "Too many pending payments",
            f"Un payeur ne peut pas avoir plus de {MAX_PROCESSING_PER_PAYER} paiements en cours.",
            headers={"Retry-After": "5"},
        )

    eligible = eligible_operators(row["payer_phone"])
    if not eligible:
        raise ProblemError(
            422, "no_eligible_operator", "No eligible operator", "Aucun operateur pour ce numero."
        )
    candidates = rank_operators(eligible, await recent_success_rates(session))

    chosen: str | None = None
    operator_ref: str | None = None
    for operator in candidates:
        breaker = get_breaker(operator)
        if not breaker.allow():
            log.info("operator.skipped_breaker_open", operator=operator, intent=row["id"])
            continue
        try:
            operator_ref = await initiate_payment(
                operator,
                reference=row["id"],
                amount=row["amount"],
                payer_phone=row["payer_phone"],
            )
        except OperatorRejectedError as exc:
            # Refus definitif : rien n'a ete debite, on peut basculer sans risque de double debit.
            breaker.record_failure()
            log.warning("operator.rejected_failover", operator=operator, reason=str(exc))
            continue
        except Exception as exc:  # incertain (timeout...) : on NE bascule PAS
            breaker.record_failure()
            log.warning("operator.uncertain_no_failover", operator=operator, reason=str(exc))
            chosen = operator
            break
        breaker.record_success()
        chosen = operator
        break

    if chosen is None:
        raise ProblemError(
            503,
            "no_operator_available",
            "No operator available",
            "Aucun operateur eligible n'est disponible. Reessayez plus tard.",
            headers={"Retry-After": "5"},
        )
    return await transition(
        session,
        row,
        Event.CONFIRM,
        cause="merchant_confirm",
        actor=f"merchant:{merchant_id}",
        extra_sets="operator = :operator, operator_ref = :operator_ref",
        params={"operator": chosen, "operator_ref": operator_ref},
    )


async def post_payment_success(session: AsyncSession, row: Mapping[str, Any]) -> str:
    live = row["livemode"]
    entries = [
        Entry(account(live, "operator_clearing", row["operator"]), row["amount"]),
        Entry(account(live, "merchant_pending", row["merchant_id"]), -row["net"]),
        Entry(account(live, "xaalis_revenue"), -row["fee"]),
    ]
    entries = [e for e in entries if e.amount != 0]  # net = 0 possible pour 100 FCFA
    return await post_transaction(
        session, kind="payment", ref=row["id"], livemode=live, entries=entries
    )


async def _alert(
    session: AsyncSession, kind: str, intent_id: str | None, operator: str, detail: str
) -> None:
    await session.execute(
        text(
            "INSERT INTO reconciliation_alerts (kind, intent_id, operator, detail) "
            "VALUES (:k, :i, :o, :d)"
        ),
        {"k": kind, "i": intent_id, "o": operator, "d": detail},
    )


async def process_callback(session: AsyncSession, operator: str, fields: Mapping[str, str]) -> str:
    """Traite un callback operateur deja authentifie. Idempotent : la reference operateur est
    unique, un second envoi (Teranga) est un no-op. Retourne le resultat du traitement."""
    operator_ref = fields.get("operator_ref", "")
    reference = fields.get("reference", "")
    status = fields.get("status", "")
    if not operator_ref or not reference or status not in ("success", "failed"):
        raise ProblemError(422, "invalid_callback", "Invalid callback", "Callback incomplet.")
    amount_raw = fields.get("amount", "")
    amount = int(amount_raw) if amount_raw.isdigit() else None

    inserted = (
        await session.execute(
            text(
                "INSERT INTO operator_callbacks (operator, operator_ref, intent_id, status, payload) "
                "VALUES (:o, :r, :i, :s, :p) ON CONFLICT (operator, operator_ref) DO NOTHING "
                "RETURNING id"
            ),
            {
                "o": operator,
                "r": operator_ref,
                "i": reference,
                "s": status,
                "p": json.dumps(dict(fields), sort_keys=True),
            },
        )
    ).first()
    if inserted is None:
        return "duplicate"

    found = (
        (
            await session.execute(
                text(f"SELECT {INTENT_COLUMNS} FROM payment_intents WHERE id = :id FOR UPDATE"),  # noqa: S608
                {"id": reference},
            )
        )
        .mappings()
        .first()
    )
    row: dict[str, Any] | None = dict(found) if found is not None else None
    outcome = "processed"
    if row is None:
        outcome = "unknown_intent"
    elif row["operator"] != operator:
        outcome = "rejected"
        await _alert(session, "operator_mismatch", row["id"], operator, "operateur inattendu")
    elif row["status"] == Status.EXPIRED:
        # XG-07 : enregistre, aucun changement d'etat, alerte de rapprochement.
        outcome = "late"
        await _alert(
            session, "late_callback", row["id"], operator, f"callback {status} apres expiration"
        )
    elif row["status"] != Status.PROCESSING:
        outcome = "ignored"
        if status == "success":
            await _alert(
                session, "unexpected_callback", row["id"], operator, f"statut {row['status']}"
            )
    elif status == "success" and amount is not None and amount != row["amount"]:
        outcome = "rejected"
        await _alert(session, "callback_amount_mismatch", row["id"], operator, f"montant {amount}")
    else:
        merchant_id, livemode = row["merchant_id"], row["livemode"]
        if status == "success":
            updated = await transition(
                session,
                row,
                Event.CALLBACK_OK,
                cause=f"callback:{operator}",
                actor=f"operator:{operator}",
                extra_sets="succeeded_at = now(), operator_ref = :oref",
                params={"oref": operator_ref},
            )
            await post_payment_success(session, updated)
            event_type = "payment.succeeded"
        else:
            updated = await transition(
                session,
                row,
                Event.CALLBACK_KO,
                cause=f"callback:{operator}",
                actor=f"operator:{operator}",
                extra_sets="operator_ref = :oref",
                params={"oref": operator_ref},
            )
            event_type = "payment.failed"
        await emit_event(
            session,
            merchant_id=merchant_id,
            livemode=livemode,
            event_type=event_type,
            data={"object": intent_dict(updated)},
        )
    await session.execute(
        text(
            "UPDATE operator_callbacks SET outcome = :o WHERE operator = :op AND operator_ref = :r"
        ),
        {"o": outcome, "op": operator, "r": operator_ref},
    )
    return outcome


async def expire_due(session: AsyncSession, limit: int = 100) -> int:
    """XG-07 : expire les intents created/processing dont le delai de 15 min est ecoule."""
    rows = (
        (
            await session.execute(
                text(
                    f"SELECT {INTENT_COLUMNS} FROM payment_intents "  # noqa: S608
                    "WHERE status IN ('created', 'processing') AND expires_at <= now() "
                    "ORDER BY expires_at LIMIT :n FOR UPDATE SKIP LOCKED"
                ),
                {"n": limit},
            )
        )
        .mappings()
        .all()
    )
    for raw in rows:
        row = dict(raw)
        updated = await transition(session, row, Event.EXPIRE, cause="ttl", actor="worker")
        await emit_event(
            session,
            merchant_id=row["merchant_id"],
            livemode=row["livemode"],
            event_type="payment.expired",
            data={"object": intent_dict(updated)},
        )
    return len(rows)
