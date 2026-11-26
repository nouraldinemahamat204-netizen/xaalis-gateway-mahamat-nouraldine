"""Simulateur des trois operateurs de mobile money (lot 3).

| Operateur      | Prefixes | Latence callback | Echec | Particularite                        |
| gopay          | 77, 78   | 1 a 3 s          | 5 %   | callback JSON signe HMAC             |
| teranga        | 76, 70   | 2 a 10 s         | 10 %  | form-urlencoded, doublon frequent    |
| ndiaga         | 75, 77   | 0,5 a 2 s        | 3 %   | HTTP 503 pendant des fenetres de panne |

POST /_chaos force pannes, latences, issues. Les releves CSV (lot 6) sont generes a partir des
paiements reussis, avec des anomalies injectees volontairement (voir `_with_anomalies`).
"""

import asyncio
import csv
import hashlib
import hmac
import io
import json
import random
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import structlog
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from xaalis.core.config import get_settings

log = structlog.get_logger()
app = FastAPI(title="Xaalis operators simulator")

OPERATOR_NAMES = ("gopay", "teranga", "ndiaga")


@dataclass(frozen=True)
class Profile:
    prefixes: tuple[str, ...]
    latency_ms: tuple[int, int]
    failure_permille: int
    body_format: Literal["json", "form"]
    duplicate_permille: int
    ref_prefix: str


PROFILES: dict[str, Profile] = {
    "gopay": Profile(("77", "78"), (1000, 3000), 50, "json", 0, "gp"),
    "teranga": Profile(("76", "70"), (2000, 10000), 100, "form", 300, "tm"),
    "ndiaga": Profile(("75", "77"), (500, 2000), 30, "json", 0, "nc"),
}


@dataclass
class Chaos:
    down: bool = False
    down_until: float = 0.0
    latency_ms: tuple[int, int] | None = None
    failure_permille: int | None = None
    force_outcome: Literal["success", "failed"] | None = None
    duplicate_callback: bool | None = None
    hang_seconds: int = 0
    outage_every_s: int = 0
    outage_duration_s: int = 0


@dataclass
class Payment:
    operator: str
    operator_ref: str
    reference: str
    amount: int
    payer_phone: str
    callback_url: str


@dataclass
class SimState:
    chaos: dict[str, Chaos] = field(default_factory=lambda: {n: Chaos() for n in OPERATOR_NAMES})
    payments: dict[tuple[str, str], Payment] = field(default_factory=dict)
    calls: dict[str, int] = field(default_factory=lambda: dict.fromkeys(OPERATOR_NAMES, 0))
    statement_log: list[dict[str, Any]] = field(default_factory=list)
    callbacks_sent: int = 0
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


STATE = SimState()
_callback_client: httpx.AsyncClient | None = None


def set_callback_client(client: httpx.AsyncClient | None) -> None:
    global _callback_client
    _callback_client = client


def _client() -> httpx.AsyncClient:
    global _callback_client
    if _callback_client is None:
        _callback_client = httpx.AsyncClient(timeout=httpx.Timeout(5.0))
    return _callback_client


def _is_down(operator: str) -> bool:
    chaos = STATE.chaos[operator]
    now = time.time()
    if chaos.down or now < chaos.down_until:
        return True
    return bool(
        chaos.outage_every_s
        and chaos.outage_duration_s
        and now % chaos.outage_every_s < chaos.outage_duration_s
    )


def sign(body: bytes) -> str:
    return hmac.new(get_settings().operator_secret.encode(), body, hashlib.sha256).hexdigest()


class PaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=1, max_length=64)
    amount: int = Field(ge=1)
    payer_phone: str = Field(min_length=5, max_length=20)
    callback_url: str = Field(min_length=1, max_length=500)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/{operator}/payments", status_code=202)
async def create_payment(operator: str, body: PaymentRequest) -> JSONResponse:
    if operator not in PROFILES:
        return JSONResponse({"error": "unknown operator"}, status_code=404)
    STATE.calls[operator] += 1
    if _is_down(operator):
        return JSONResponse({"error": "service unavailable"}, status_code=503)
    profile = PROFILES[operator]
    if body.payer_phone[4:6] not in profile.prefixes:
        return JSONResponse({"error": "unsupported prefix"}, status_code=422)

    key = (operator, body.reference)
    existing = STATE.payments.get(key)
    if existing is not None:  # idempotent sur `reference` : jamais deux debits
        return JSONResponse(
            {"operator_ref": existing.operator_ref, "status": "pending"}, status_code=202
        )

    payment = Payment(
        operator=operator,
        operator_ref=f"{profile.ref_prefix}_{secrets.token_hex(8)}",
        reference=body.reference,
        amount=body.amount,
        payer_phone=body.payer_phone,
        callback_url=body.callback_url,
    )
    STATE.payments[key] = payment
    task = asyncio.create_task(_deliver_later(payment))
    STATE.tasks.add(task)
    task.add_done_callback(STATE.tasks.discard)

    hang = STATE.chaos[operator].hang_seconds
    if hang:  # le debit est accepte mais la reponse n'arrive jamais a temps : cas « incertain »
        await asyncio.sleep(hang)
    return JSONResponse(
        {"operator_ref": payment.operator_ref, "status": "pending"}, status_code=202
    )


async def _deliver_later(payment: Payment) -> None:
    profile = PROFILES[payment.operator]
    chaos = STATE.chaos[payment.operator]
    low, high = chaos.latency_ms or profile.latency_ms
    await asyncio.sleep(random.randint(low, high) / 1000)  # noqa: S311

    failure = (
        chaos.failure_permille if chaos.failure_permille is not None else profile.failure_permille
    )
    outcome: str = chaos.force_outcome or (
        "failed" if random.randint(1, 1000) <= failure else "success"  # noqa: S311
    )
    fields = {
        "operator_ref": payment.operator_ref,
        "reference": payment.reference,
        "status": outcome,
        "amount": str(payment.amount),
    }
    if outcome == "success":
        STATE.statement_log.append(
            {
                "operator": payment.operator,
                "operator_ref": payment.operator_ref,
                "reference": payment.reference,
                "amount": payment.amount,
                "timestamp": datetime.now(UTC),
            }
        )
    duplicate = (
        chaos.duplicate_callback
        if chaos.duplicate_callback is not None
        else random.randint(1, 1000) <= profile.duplicate_permille  # noqa: S311
    )
    for _ in range(2 if duplicate else 1):
        await _post_callback(payment, profile, fields)


async def _post_callback(payment: Payment, profile: Profile, fields: dict[str, str]) -> None:
    if profile.body_format == "json":
        body = json.dumps(fields, separators=(",", ":")).encode()
        content_type = "application/json"
    else:
        body = urlencode(fields).encode()
        content_type = "application/x-www-form-urlencoded"
    headers = {"Content-Type": content_type, "X-Operator-Signature": sign(body)}
    for attempt in range(3):
        try:
            response = await _client().post(payment.callback_url, content=body, headers=headers)
            if response.status_code < 500:
                STATE.callbacks_sent += 1
                return
        except httpx.HTTPError as exc:
            log.warning("sim.callback_failed", attempt=attempt, error=type(exc).__name__)
        await asyncio.sleep(0.2 * (attempt + 1))


async def drain() -> None:
    """Attend la fin de tous les callbacks planifies (tests deterministes)."""
    while STATE.tasks:
        await asyncio.gather(*list(STATE.tasks), return_exceptions=True)


class ChaosRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operator: Literal["gopay", "teranga", "ndiaga", "all"] = "all"
    reset: bool = False
    down: bool | None = None
    down_seconds: int | None = Field(default=None, ge=0, le=86_400)
    latency_min_ms: int | None = Field(default=None, ge=0, le=60_000)
    latency_max_ms: int | None = Field(default=None, ge=0, le=60_000)
    failure_permille: int | None = Field(default=None, ge=0, le=1000)
    force_outcome: Literal["success", "failed", "random"] | None = None
    duplicate_callback: bool | None = None
    hang_seconds: int | None = Field(default=None, ge=0, le=300)
    outage_every_s: int | None = Field(default=None, ge=0, le=86_400)
    outage_duration_s: int | None = Field(default=None, ge=0, le=86_400)


@app.post("/_chaos")
async def chaos(body: ChaosRequest) -> dict[str, Any]:
    targets = OPERATOR_NAMES if body.operator == "all" else (body.operator,)
    for name in targets:
        c = STATE.chaos[name]
        if body.reset:
            STATE.chaos[name] = c = Chaos()
        if body.down is not None:
            c.down = body.down
        if body.down_seconds is not None:
            c.down_until = time.time() + body.down_seconds
        if body.latency_min_ms is not None or body.latency_max_ms is not None:
            low = body.latency_min_ms if body.latency_min_ms is not None else 0
            high = body.latency_max_ms if body.latency_max_ms is not None else low
            c.latency_ms = (min(low, high), max(low, high))
        if body.failure_permille is not None:
            c.failure_permille = body.failure_permille
        if body.force_outcome is not None:
            c.force_outcome = None if body.force_outcome == "random" else body.force_outcome
        if body.duplicate_callback is not None:
            c.duplicate_callback = body.duplicate_callback
        if body.hang_seconds is not None:
            c.hang_seconds = body.hang_seconds
        if body.outage_every_s is not None:
            c.outage_every_s = body.outage_every_s
        if body.outage_duration_s is not None:
            c.outage_duration_s = body.outage_duration_s
    return await state()


@app.get("/_state")
async def state() -> dict[str, Any]:
    by_reference: dict[str, set[str]] = {}
    for operator, reference in STATE.payments:
        by_reference.setdefault(reference, set()).add(operator)
    return {
        "operators": {
            name: {
                "down": _is_down(name),
                "calls": STATE.calls[name],
                "accepted": sum(1 for (op, _) in STATE.payments if op == name),
            }
            for name in OPERATOR_NAMES
        },
        "double_debits": sorted(ref for ref, ops in by_reference.items() if len(ops) > 1),
        "callbacks_sent": STATE.callbacks_sent,
        "pending_callbacks": len(STATE.tasks),
    }


@app.post("/_drain")
async def drain_endpoint() -> dict[str, str]:
    await drain()
    return {"status": "drained"}


@app.post("/_reset")
async def reset() -> dict[str, str]:
    for task in list(STATE.tasks):
        task.cancel()
    STATE.chaos = {n: Chaos() for n in OPERATOR_NAMES}
    STATE.payments.clear()
    STATE.calls = dict.fromkeys(OPERATOR_NAMES, 0)
    STATE.statement_log.clear()
    STATE.callbacks_sent = 0
    STATE.tasks.clear()
    return {"status": "reset"}


def _with_anomalies(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Anomalies deterministes injectees dans le releve d'UN operateur (lignes triees par date) :
    - ligne 1 : montant different (+100)       -> amount_mismatch
    - ligne 2 : ligne dupliquee                -> duplicate
    - ligne 3 : ligne retiree                  -> missing_in_statement
    - toujours : une ligne en trop (inconnue)  -> missing_in_ledger"""
    result = [dict(line) for line in lines]
    if not result:
        return result
    result[0]["amount"] += 100
    if len(result) >= 2:
        result.append(dict(result[1]))
    if len(result) >= 3:
        del result[2]
    result.append(
        {
            "operator": result[0]["operator"],
            "operator_ref": f"{PROFILES[result[0]['operator']].ref_prefix}_ghost",
            "reference": "pi_GHOST00000000000000000000",
            "amount": 5000,
            "timestamp": result[0]["timestamp"],
        }
    )
    return result


def build_statement(day: date, operator: str | None, anomalies: bool) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        ["operator", "operator_ref", "reference", "amount", "currency", "status", "timestamp"]
    )
    for name in OPERATOR_NAMES if operator is None else (operator,):
        lines = sorted(
            (
                entry
                for entry in STATE.statement_log
                if entry["operator"] == name and entry["timestamp"].date() == day
            ),
            key=lambda e: (e["timestamp"], e["operator_ref"]),
        )
        for line in _with_anomalies(lines) if anomalies else lines:
            writer.writerow(
                [
                    line["operator"],
                    line["operator_ref"],
                    line["reference"],
                    line["amount"],
                    "XOF",
                    "success",
                    line["timestamp"].isoformat().replace("+00:00", "Z"),
                ]
            )
    return out.getvalue()


@app.get("/statements/{day}.csv", response_class=PlainTextResponse)
async def statement(
    day: date,
    operator: Literal["gopay", "teranga", "ndiaga"] | None = None,
    anomalies: Literal["default", "none"] = Query("default"),
) -> PlainTextResponse:
    return PlainTextResponse(
        build_statement(day, operator, anomalies == "default"), media_type="text/csv"
    )
