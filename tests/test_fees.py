import pytest
from hypothesis import given
from hypothesis import strategies as st

from xaalis.ledger.service import Entry, UnbalancedTransactionError, validate_entries
from xaalis.payments.fees import MAX_AMOUNT, MIN_AMOUNT, commission, net


@pytest.mark.parametrize(
    ("amount", "fee", "expected_net"),
    [(1_000, 100, 900), (10_000, 180, 9_820), (12_345, 223, 12_122), (500_000, 5_000, 495_000)],
)
def test_xg04_xg05_commission_examples(amount: int, fee: int, expected_net: int) -> None:
    assert commission(amount) == fee
    assert net(amount) == expected_net


@given(st.integers(min_value=MIN_AMOUNT, max_value=MAX_AMOUNT))
def test_xg05_commission_always_within_bounds(amount: int) -> None:
    assert 100 <= commission(amount) <= 5_000


@given(st.integers(min_value=MIN_AMOUNT, max_value=MAX_AMOUNT))
def test_xg04_commission_is_ceil_of_1_8_percent_when_unclamped(amount: int) -> None:
    fee = commission(amount)
    if 100 < fee < 5_000:
        assert (fee - 1) * 1000 < amount * 18 <= fee * 1000


def test_xg16_balanced_entries_accepted() -> None:
    validate_entries(
        [
            Entry("operator_clearing:gopay", 10_000),
            Entry("merchant_pending:m_42", -9_820),
            Entry("xaalis_revenue", -180),
        ]
    )


@pytest.mark.parametrize(
    "entries",
    [
        [Entry("a", 100), Entry("b", -99)],
        [Entry("a", 100)],
        [Entry("a", 0), Entry("b", 0)],
        [Entry("a", 100.0), Entry("b", -100.0)],  # type: ignore[arg-type]
    ],
)
def test_xg16_unbalanced_or_invalid_entries_rejected(entries: list[Entry]) -> None:
    with pytest.raises(UnbalancedTransactionError):
        validate_entries(entries)
