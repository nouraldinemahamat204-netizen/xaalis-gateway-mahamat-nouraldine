"""Middleware ASGI pur : request_id (X-Request-Id), taille maximale du corps (API4), latence."""

import re
import time
import uuid
from typing import Any

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xaalis.core.config import get_settings
from xaalis.core.errors import ProblemError, problem_response
from xaalis.core.logging import request_id_var
from xaalis.core.metrics import REQUEST_LATENCY

log = structlog.get_logger()
_SAFE_ID = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope["headers"]}
        raw_id = headers.get(b"x-request-id", b"").decode("latin-1")
        request_id = raw_id if _SAFE_ID.match(raw_id) else f"req_{uuid.uuid4().hex[:16]}"
        token = request_id_var.set(request_id)
        max_bytes = get_settings().max_body_bytes
        status_code = 500
        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message = {
                    **message,
                    "headers": [
                        *message.get("headers", []),
                        (b"x-request-id", request_id.encode()),
                    ],
                }
            await send(message)

        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > max_bytes:
            response = problem_response(
                413, "payload_too_large", "Payload too large", f"Corps limite a {max_bytes} octets."
            )
            await response(scope, receive, send_wrapper)
        else:
            received = 0

            async def limited_receive() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > max_bytes:
                        raise ProblemError(
                            413,
                            "payload_too_large",
                            "Payload too large",
                            f"Corps limite a {max_bytes} octets.",
                        )
                return message

            try:
                await self.app(scope, limited_receive, send_wrapper)
            finally:
                route: Any = scope.get("route")
                template = getattr(route, "path", None) or "unmatched"
                REQUEST_LATENCY.labels(scope["method"], template, str(status_code)).observe(
                    time.perf_counter() - started
                )
        request_id_var.reset(token)
