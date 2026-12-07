"""Soldes, remboursements (XG-08 a XG-11), virements et reglement T+1 (lot 6).

Verrouillage (ADR 0004) : READ COMMITTED + verrous pessimistes. Ordre constant pour eviter les
deadlocks : (1) la ligne d'environnement du marchand, (2) la ligne de l'intent.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.errors import ProblemError
from xaalis.core.ids import new_id
from xaalis.ledger.accounts import account
from xaalis.ledger.service import Entry, post_transaction
from xaalis.payments.serializers import intent_dict, iso
from xaalis.payments.service import find_intent, invalid_transition, transition
from xaalis.payments.state_machine import Event, Status
from xaalis.webhooks.outbox import emit_event

REFUND_WINDOW_DAYS = 30
REFUNDABLE = (Status.SUCCEEDED.value, Status.PARTIALLY_REFUNDED.value)


@dataclass(frozen=True, slots=True)
class Balances:
    pending: int
    available: int
    paid_out: int


async def lock_environment(session: AsyncSession, merchant_id: str, livemode: bool) -> None:
    """Serialise les mouvements de fonds d'un marchand (refus de solde, virement, reglement)."""
    await session.execute(
        text(
            "SELECT 1 FROM merchant_environments "
            "WHERE merchant_id = :m AND livemode = :l FOR UPDATE"
        ),
        {"m": merchant_id, "l": livemode},
    )


async def get_balances(session: AsyncSession, merchant_id: str, livemode: bool) -> Balances:
    names = {
        "pending": account(livemode, "merchant_pending", merchant_id),
        "available": account(livemode, "merchant_available", merchant_id),
        "paid_out": account(livemode, "merchant_payout", merchant_id),
    }
    rows = await session.execute(
        text(
            "SELECT account, COALESCE(SUM(amount), 0) AS total FROM ledger_entries "
            "WHERE account = ANY(:accounts) GROUP BY account"
        ),
        {"accounts": list(names.values())},
    )
    totals = {r.account: int(r.total) for r in rows}
    # Comptes crediteurs : solde = -SUM(ecritures signees).
    return Balances(
        pending=-totals.get(names["pending"], 0),
        available=-totals.get(names["available"], 0),
        paid_out=-totals.get(names["paid_out"], 0),
    )


def _refund_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "object": "refund",
        "payment_intent": row["intent_id"],
        "amount": row["amount"],
        "currency": "XOF",
        "status": row["status"],
        "reason": row["reason"],
        "livemode": row["livemode"],
        "created_at": iso(row["created_at"]),
    }


async def create_refund(
    session: AsyncSession,
    *,
    merchant_id: str,
    livemode: bool,
    intent_id: str,
    amount: int | None,
    reason: str | None,
) -> dict[str, Any]:
    await lock_environment(session, merchant_id, livemode)  # (1) environnement
    row = await find_intent(session, merchant_id, livemode, intent_id, for_update=True)  # (2)

    if row["status"] not in REFUNDABLE:
        raise invalid_transition(row["status"])

    window = (
        await session.execute(
            text("SELECT now() > CAST(:t AS timestamptz) + interval '30 days' AS expired"),
            {"t": row["succeeded_at"]},
        )
    ).scalar_one()
    if window:
        raise ProblemError(
            409,
            "refund_window_expired",
            "Refund window expired",
            f"Un remboursement doit etre demande dans les {REFUND_WINDOW_DAYS} jours.",
        )

    remaining = row["amount"] - row["amount_refunded"]
    refund_amount = remaining if amount is None else amount
    if refund_amount > remaining:  # XG-09 : verifie sous le verrou de l'intent
        raise ProblemError(
            409,
            "refund_exceeds_amount",
            "Refund exceeds payment",
            f"Montant restant remboursable : {remaining} XOF.",
        )

    balances = await get_balances(session, merchant_id, livemode)  # XG-11
    if balances.pending + balances.available < refund_amount:
        raise ProblemError(
            409,
            "insufficient_balance",
            "Insufficient balance",
            "Le solde du marchand (pending + available) est insuffisant.",
        )

    # XG-10 : on rembourse le montant demande ; la commission n'est jamais rendue. Le marchand
    # supporte donc la commission initiale sur un remboursement total.
    from_available = min(balances.available, refund_amount)
    from_pending = refund_amount - from_available
    entries = [
        Entry(account(livemode, "merchant_available", merchant_id), from_available),
        Entry(account(livemode, "merchant_pending", merchant_id), from_pending),
        Entry(account(livemode, "operator_clearing", row["operator"]), -refund_amount),
    ]
    tx_id = await post_transaction(
        session,
        kind="refund",
        ref=row["id"],
        livemode=livemode,
        entries=[e for e in entries if e.amount != 0],
    )
    refund_id = new_id("re")
    refund = (
        (
            await session.execute(
                text(
                    "INSERT INTO refunds (id, intent_id, merchant_id, livemode, amount, reason, "
                    "ledger_tx_id) VALUES (:id, :i, :m, :l, :a, :r, :tx) "
                    "RETURNING id, intent_id, amount, status, reason, livemode, created_at"
                ),
                {
                    "id": refund_id,
                    "i": row["id"],
                    "m": merchant_id,
                    "l": livemode,
                    "a": refund_amount,
                    "r": reason,
                    "tx": tx_id,
                },
            )
        )
        .mappings()
        .one()
    )
    full = refund_amount == remaining
    updated = await transition(
        session,
        row,
        Event.REFUND_FULL if full else Event.REFUND_PARTIAL,
        cause="refund",
        actor=f"merchant:{merchant_id}",
        extra_sets="amount_refunded = amount_refunded + :r",
        params={"r": refund_amount},
    )
    result = _refund_dict(dict(refund))
    await emit_event(
        session,
        merchant_id=merchant_id,
        livemode=livemode,
        event_type="refund.succeeded",
        data={"object": result, "payment_intent": intent_dict(updated)},
    )
    return result


async def create_payout(
    session: AsyncSession, *, merchant_id: str, livemode: bool
) -> dict[str, Any]:
    """Vire TOUT le solde available vers merchant_payout."""
    await lock_environment(session, merchant_id, livemode)
    balances = await get_balances(session, merchant_id, livemode)
    if balances.available <= 0:
        raise ProblemError(
            409, "insufficient_balance", "Nothing to pay out", "Le solde available est nul."
        )
    amount = balances.available
    tx_id = await post_transaction(
        session,
        kind="payout",
        ref=None,
        livemode=livemode,
        entries=[
            Entry(account(livemode, "merchant_available", merchant_id), amount),
            Entry(account(livemode, "merchant_payout", merchant_id), -amount),
        ],
    )
    payout = (
        (
            await session.execute(
                text(
                    "INSERT INTO payouts (id, merchant_id, livemode, amount, ledger_tx_id) "
                    "VALUES (:id, :m, :l, :a, :tx) "
                    "RETURNING id, amount, status, livemode, created_at"
                ),
                {"id": new_id("po"), "m": merchant_id, "l": livemode, "a": amount, "tx": tx_id},
            )
        )
        .mappings()
        .one()
    )
    result = {
        "id": payout["id"],
        "object": "payout",
        "amount": payout["amount"],
        "currency": "XOF",
        "status": payout["status"],
        "livemode": payout["livemode"],
        "created_at": iso(payout["created_at"]),
    }
    await emit_event(
        session,
        merchant_id=merchant_id,
        livemode=livemode,
        event_type="payout.paid",
        data={"object": result},
    )
    return result


async def settle(session: AsyncSession, as_of: date) -> dict[str, int]:
    """Reglement T+1 (XG-15, heure de Dakar = UTC) : les fonds d'un paiement reussi le jour J,
    rapproche SANS ecart, passent de pending a available a partir de J+1.

    Un intent est eligible si succeeded_at (UTC) < as_of et si le rapprochement l'a valide.
    Le montant deplace est borne par le solde pending courant (les remboursements ont pu en
    consommer une partie) : la somme pending + available du marchand reste inchangee."""
    candidates = (
        await session.execute(
            text(
                "SELECT id, merchant_id, livemode, net FROM payment_intents "
                "WHERE settled_at IS NULL AND reconciled "
                "AND status IN ('succeeded', 'partially_refunded', 'refunded') "
                "AND (succeeded_at AT TIME ZONE 'UTC')::date < :as_of "
                "ORDER BY merchant_id, livemode, id"
            ),
            {"as_of": as_of},
        )
    ).all()
    settled = 0
    moved = 0
    locked: set[tuple[str, bool]] = set()
    for cand in candidates:
        env = (cand.merchant_id, cand.livemode)
        if env not in locked:
            await lock_environment(session, *env)
            locked.add(env)
        balances = await get_balances(session, cand.merchant_id, cand.livemode)
        amount = min(cand.net, max(balances.pending, 0))
        if amount > 0:
            await post_transaction(
                session,
                kind="settlement",
                ref=cand.id,
                livemode=cand.livemode,
                entries=[
                    Entry(account(cand.livemode, "merchant_pending", cand.merchant_id), amount),
                    Entry(account(cand.livemode, "merchant_available", cand.merchant_id), -amount),
                ],
            )
            moved += amount
        await session.execute(
            text("UPDATE payment_intents SET settled_at = now() WHERE id = :id"), {"id": cand.id}
        )
        settled += 1
    return {"settled_intents": settled, "amount_moved": moved}
