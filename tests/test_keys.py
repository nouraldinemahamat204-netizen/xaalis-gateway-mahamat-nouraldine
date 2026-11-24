import pytest

from xaalis.merchants.keys import (
    generate_public_key,
    generate_secret_key,
    hash_secret,
    parse_secret_key,
)


@pytest.mark.parametrize("livemode", [False, True])
def test_api2_secret_key_roundtrip(livemode: bool) -> None:
    generated = generate_secret_key(livemode, "pepper")
    env = "live" if livemode else "test"
    assert generated.secret_key.startswith(f"sk_{env}_{generated.lookup}_")
    assert parse_secret_key(generated.secret_key) == (livemode, generated.lookup)
    assert generated.secret_hash == hash_secret(generated.secret_key, "pepper")
    assert len(generated.secret_hash) == 64
    assert generated.secret_key not in generated.secret_hash


def test_api2_hash_depends_on_pepper() -> None:
    key = generate_secret_key(False, "pepper-a").secret_key
    assert hash_secret(key, "pepper-a") != hash_secret(key, "pepper-b")


def test_api2_two_generated_keys_differ() -> None:
    assert generate_secret_key(False, "p").secret_key != generate_secret_key(False, "p").secret_key


def test_public_key_prefix() -> None:
    assert generate_public_key(False).startswith("pk_test_")
    assert generate_public_key(True).startswith("pk_live_")


@pytest.mark.parametrize(
    "token",
    ["", "sk_test_", "sk_test_zzzzzzzz_abc", "sk_test_deadbeef", "sk_test_deadbeef_", "pk_test_x"],
)
def test_api2_malformed_keys_rejected(token: str) -> None:
    assert parse_secret_key(token) is None
