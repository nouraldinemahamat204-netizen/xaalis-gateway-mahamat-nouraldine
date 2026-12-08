"""Tests du ledger contre un vrai PostgreSQL (immuabilite + equilibre differe)."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from xaalis.ledger.service import Entry, balance, health, post_transaction


@pytest.fixture
async def sessionmaker(database_url: str):  # type: ignore[no-untyped-def]
    engine = create_async_engine(database_url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_xg16_payment_posts_and_balances(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    pending = f"merchant_pending:m_{uuid4().hex}"
    async with sessionmaker() as session, session.begin():
        await post_transaction(
            session,
            kind="payment",
            ref="pi_test",
            livemode=False,
            entries=[
                Entry("operator_clearing:gopay", 10_000),
                Entry(pending, -9_820),
                Entry("xaalis_revenue", -180),
            ],
        )
    async with sessionmaker() as session:
        assert await balance(session, pending) == 9_820
        assert (await health(session))["balanced"] is True


async def test_xg16_db_rejects_unbalanced_even_if_python_check_bypassed(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(DBAPIError):
        async with sessionmaker() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO ledger_transactions (id, kind, livemode) "
                    "VALUES ('ltx_bad', 'test', false)"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO ledger_entries (tx_id, account, amount) VALUES ('ltx_bad','a',50)"
                )
            )


async def test_xg16_entries_are_immutable(sessionmaker) -> None:  # type: ignore[no-untyped-def]
    async with sessionmaker() as session, session.begin():
        await post_transaction(
            session,
            kind="t",
            ref=None,
            livemode=False,
            entries=[Entry("a", 5), Entry("b", -5)],
        )
    with pytest.raises(DBAPIError):
        async with sessionmaker() as session, session.begin():
            await session.execute(text("UPDATE ledger_entries SET amount = amount + 1"))
    with pytest.raises(DBAPIError):
        async with sessionmaker() as session, session.begin():
            await session.execute(text("DELETE FROM ledger_entries"))
