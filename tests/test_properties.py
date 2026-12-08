"""Proprietes (Hypothesis) : frais, ledger, machine a etats, backoff."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from xaalis.ledger.service import Entry, UnbalancedTransactionError, validate_entries
from xaalis.payments.fees import MAX_FEE, MIN_FEE, commission, net
from xaalis.payments.state_machine import (
    TERMINAL,
    TRANSITIONS,
    Event,
    InvalidTransitionError,
    Status,
    next_status,
)
from xaalis.webhooks.delivery import backoff_delay

amounts = st.integers(min_value=100, max_value=2_000_000)
nonzero = st.integers(min_value=-(10**9), max_value=10**9).filter(bool)


@given(amounts)
def test_fee_is_bounded_and_conserves_money(amount: int) -> None:
    fee = commission(amount)
    assert MIN_FEE <= fee <= MAX_FEE
    assert fee + net(amount) == amount
    assert net(amount) >= 0


@given(amounts, amounts)
def test_fee_is_monotonic(a: int, b: int) -> None:
    low, high = sorted((a, b))
    assert commission(low) <= commission(high)


@given(st.lists(nonzero, min_size=1, max_size=10))
def test_balanced_transactions_are_accepted(values: list[int]) -> None:
    entries = [Entry("a", v) for v in values]
    if total := sum(values):
        entries.append(Entry("b", -total))
    if len(entries) >= 2:
        validate_entries(entries)


@given(st.lists(nonzero, max_size=10).filter(lambda v: sum(v) != 0))
def test_unbalanced_transactions_are_rejected(values: list[int]) -> None:
    with pytest.raises(UnbalancedTransactionError):
        validate_entries([Entry("a", v) for v in values])


@given(st.lists(st.sampled_from(list(Event)), max_size=30))
def test_random_event_sequences_respect_the_table(events: list[Event]) -> None:
    status = Status.CREATED
    for event in events:
        try:
            new = next_status(status, event)
        except InvalidTransitionError:
            assert (status, event) not in TRANSITIONS
            continue
        assert status not in TERMINAL
        status = new


@given(st.integers(1, 7), st.integers(-20, 20))
def test_backoff_stays_within_jitter(attempt: int, jitter: int) -> None:
    base = 15 * 4 ** (attempt - 1)
    assert base * 80 // 100 <= backoff_delay(attempt, lambda: jitter) <= base * 120 // 100
