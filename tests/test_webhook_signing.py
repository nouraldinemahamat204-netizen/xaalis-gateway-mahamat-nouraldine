import hashlib
import hmac

import pytest

from xaalis.webhooks.delivery import MAX_ATTEMPTS, backoff_delay, sign_payload


def test_webhook_signature_matches_hmac_sha256_format() -> None:
    body = '{"amount":100,"id":"evt_1"}'
    timestamp = 1_700_000_000
    digest = hmac.new(b"test-secret", f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()
    assert sign_payload("test-secret", body, timestamp) == f"t={timestamp},v1={digest}"


def test_webhook_signature_changes_with_body_timestamp_or_secret() -> None:
    signature = sign_payload("secret-a", "{}", 123)
    assert sign_payload("secret-a", '{"x":1}', 123) != signature
    assert sign_payload("secret-a", "{}", 124) != signature
    assert sign_payload("secret-b", "{}", 123) != signature


@pytest.mark.parametrize(
    ("attempt", "jitter", "expected"),
    [(1, 0, 15), (2, 0, 60), (3, 0, 240), (1, 20, 18), (1, -20, 12)],
)
def test_webhook_backoff_delay_has_exponential_schedule_and_jitter(
    attempt: int, jitter: int, expected: int
) -> None:
    assert backoff_delay(attempt, rng=lambda: jitter) == expected


def test_webhook_backoff_never_becomes_zero() -> None:
    assert backoff_delay(MAX_ATTEMPTS, rng=lambda: -20) > 0
