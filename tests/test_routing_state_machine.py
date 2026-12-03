from fractions import Fraction

import pytest

from xaalis.payments import fees
from xaalis.payments.breaker import BreakerState, CircuitBreaker
from xaalis.payments.domain import is_valid_phone, mask_phone
from xaalis.payments.routing import eligible_operators, rank_operators
from xaalis.payments.state_machine import Event, InvalidTransitionError, Status, next_status


@pytest.mark.parametrize(
    ("phone", "expected"),
    [
        ("+221771234512", True),
        ("+221781234512", True),
        ("+221701234512", True),
        ("+221761234512", True),
        ("+22177123451", False),
        ("00221771234512", False),
    ],
)
def test_senegalese_phone_validation(phone: str, expected: bool) -> None:
    assert is_valid_phone(phone) is expected


def test_phone_masking_hides_all_but_operator_prefix_and_suffix() -> None:
    assert mask_phone("+221771234512") == "+221 77 *** ** 12"


@pytest.mark.parametrize(
    ("phone", "expected"),
    [
        ("+221771234512", ["gopay", "ndiaga"]),
        ("+221781234512", ["gopay"]),
        ("+221761234512", ["teranga"]),
        ("+221701234512", ["teranga"]),
        ("+221751234512", ["ndiaga"]),
        ("+221741234512", []),
    ],
)
def test_eligible_operators_follow_phone_prefix(phone: str, expected: list[str]) -> None:
    assert eligible_operators(phone) == expected


def test_routing_prefers_lowest_cost_then_success_rate() -> None:
    rates = {"gopay": Fraction(99, 100), "teranga": Fraction(1), "ndiaga": Fraction(1, 2)}
    assert rank_operators(["gopay", "ndiaga", "teranga"], rates) == [
        "ndiaga",
        "gopay",
        "teranga",
    ]


def test_success_rate_does_not_override_lower_operator_cost() -> None:
    rates = {"gopay": Fraction(1), "ndiaga": Fraction(0)}
    assert rank_operators(["gopay", "ndiaga"], rates) == ["ndiaga", "gopay"]


def test_equal_cost_routing_uses_success_rate_then_operator_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(fees.OPERATOR_COST_PERMILLE, "gopay", 9)
    monkeypatch.setitem(fees.OPERATOR_COST_PERMILLE, "ndiaga", 9)
    assert rank_operators(
        ["gopay", "ndiaga"], {"gopay": Fraction(1, 2), "ndiaga": Fraction(9, 10)}
    ) == ["ndiaga", "gopay"]
    assert rank_operators(["gopay", "ndiaga"], {}) == ["gopay", "ndiaga"]


def test_payment_lifecycle_transitions_and_forbidden_transition() -> None:
    assert next_status(Status.CREATED, Event.CONFIRM) is Status.PROCESSING
    assert next_status(Status.PROCESSING, Event.CALLBACK_OK) is Status.SUCCEEDED
    assert next_status(Status.SUCCEEDED, Event.REFUND_PARTIAL) is Status.PARTIALLY_REFUNDED
    assert next_status(Status.PARTIALLY_REFUNDED, Event.REFUND_FULL) is Status.REFUNDED
    with pytest.raises(InvalidTransitionError):
        next_status(Status.CREATED, Event.CALLBACK_OK)


def test_circuit_breaker_opens_after_threshold_and_allows_single_probe() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=30, clock=lambda: now[0])
    breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED
    breaker.record_failure()
    assert breaker.state.value == BreakerState.OPEN.value
    assert not breaker.allow()

    now[0] = 30
    assert breaker.allow()
    assert breaker.state.value == BreakerState.HALF_OPEN.value
    assert not breaker.allow()
    breaker.record_success()
    assert breaker.state is BreakerState.CLOSED
    assert breaker.allow()
