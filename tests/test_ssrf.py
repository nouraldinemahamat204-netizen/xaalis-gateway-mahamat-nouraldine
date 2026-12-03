import asyncio
import socket
from types import SimpleNamespace

import pytest

from xaalis.core.errors import ProblemError
from xaalis.webhooks import ssrf


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.1.1",
        "::1",
        "::ffff:127.0.0.1",
    ],
)
def test_ssrf_blocks_private_loopback_and_link_local_addresses(address: str) -> None:
    assert ssrf.is_blocked_ip(address)


def test_ssrf_allows_public_ip() -> None:
    assert not ssrf.is_blocked_ip("1.1.1.1")


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:password@example.com/hook",
        "https://example.com:invalid/hook",
        "/relative/path",
    ],
)
def test_webhook_url_parser_rejects_invalid_urls(url: str) -> None:
    with pytest.raises(ProblemError):
        ssrf.parse_url(url)


async def test_test_mode_accepts_local_http_but_still_requires_valid_url() -> None:
    await ssrf.validate_webhook_url("http://merchant-demo:8200/webhooks", livemode=False)
    with pytest.raises(ProblemError):
        await ssrf.validate_webhook_url("file:///tmp/hook", livemode=False)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/hook",
        "https://localhost/hook",
        "https://service.internal/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.2/hook",
    ],
)
async def test_live_webhook_rejects_non_https_or_internal_hosts(url: str) -> None:
    with pytest.raises(ProblemError):
        await ssrf.validate_webhook_url(url, livemode=True)


async def test_live_webhook_accepts_public_https_ip() -> None:
    await ssrf.validate_webhook_url("https://1.1.1.1/webhooks", livemode=True)


async def test_live_webhook_rejects_dns_results_containing_private_ip(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def resolve(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.5", 443)),
        ]

    fake_loop = SimpleNamespace(getaddrinfo=resolve)
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: fake_loop)
    with pytest.raises(ProblemError):
        await ssrf.validate_webhook_url("https://hooks.example/hook", livemode=True)


async def test_live_webhook_rejects_unresolvable_dns_name(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def fail_to_resolve(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        raise OSError("DNS unavailable")

    monkeypatch.setattr(
        asyncio, "get_running_loop", lambda: SimpleNamespace(getaddrinfo=fail_to_resolve)
    )
    with pytest.raises(ProblemError):
        await ssrf.validate_webhook_url("https://hooks.example/hook", livemode=True)
