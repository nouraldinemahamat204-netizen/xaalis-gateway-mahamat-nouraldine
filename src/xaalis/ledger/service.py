"""Grand livre en partie double.

Convention : montant signe, debit > 0, credit < 0, somme d'une transaction = 0.
Aucun solde n'est stocke : il se calcule par agregation des ecritures.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID


class UnbalancedTransactionError(ValueError):
    """La somme des ecritures n'est pas nulle (ou la transaction est invalide)."""


@dataclass(frozen=True, slots=True)
class Entry:
    account: str
    amount: int  # signe : debit > 0, credit < 0


def validate_entries(entries: list[Entry]) -> None:
    if len(entries) < 2:
        raise UnbalancedTransactionError("une transaction comporte au moins 2 ecritures")
    for entry in entries:
        if type(entry.amount) is not int:  # refuse float, Decimal, bool...
            raise UnbalancedTransactionError("les montants doivent etre des entiers")
        if entry.amount == 0:
            raise UnbalancedTransactionError("une ecriture ne peut pas valoir 0")
    if sum(entry.amount for entry in entries) != 0:
        raise UnbalancedTransactionError("la somme des ecritures doit valoir 0")


async def post_transaction(
    session: AsyncSession,
    *,
    kind: str,
    ref: str | None,
    livemode: bool,
    entries: list[Entry],
) -> str:
    """Insere une transaction comptable dans la transaction SQL courante."""
    validate_entries(entries)
    tx_id = f"ltx_{ULID()}"
    await session.execute(
        text(
            "INSERT INTO ledger_transactions (id, kind, ref, livemode) "
            "VALUES (:id, :kind, :ref, :livemode)"
        ),
        {"id": tx_id, "kind": kind, "ref": ref, "livemode": livemode},
    )
    for entry in entries:
        await session.execute(
            text("INSERT INTO ledger_entries (tx_id, account, amount) VALUES (:tx, :acc, :amt)"),
            {"tx": tx_id, "acc": entry.account, "amt": entry.amount},
        )
    return tx_id


async def balance(session: AsyncSession, account: str) -> int:
    """Solde d'un compte createur (merchant_*, xaalis_revenue) = -SUM(amount)."""
    result = await session.execute(
        text("SELECT COALESCE(SUM(amount), 0) FROM ledger_entries WHERE account = :acc"),
        {"acc": account},
    )
    return -int(result.scalar_one())


async def health(session: AsyncSession) -> dict[str, int | bool]:
    """Invariant XG-16 : somme globale = 0 et aucune transaction desequilibree."""
    total = int(
        (
            await session.execute(text("SELECT COALESCE(SUM(amount), 0) FROM ledger_entries"))
        ).scalar_one()
    )
    unbalanced = int(
        (
            await session.execute(
                text(
                    "SELECT count(*) FROM (SELECT tx_id FROM ledger_entries "
                    "GROUP BY tx_id HAVING SUM(amount) <> 0) t"
                )
            )
        ).scalar_one()
    )
    return {"balanced": total == 0 and unbalanced == 0, "total": total, "unbalanced_tx": unbalanced}
