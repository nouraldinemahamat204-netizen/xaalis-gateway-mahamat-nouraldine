"""GraphQL en lecture seule pour le tableau de bord marchand (lot 7). Strawberry + DataLoader :
les champs imbriques (refunds, events) sont charges par LOT (une requete SQL pour tous les
intents de la page), jamais une requete par intent (pas de N+1)."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, NewType

import strawberry
from fastapi import Depends
from sqlalchemy import text
from strawberry.dataloader import DataLoader
from strawberry.extensions import QueryDepthLimiter
from strawberry.fastapi import BaseContext, GraphQLRouter
from strawberry.types import Info

from xaalis.core.auth import Principal, authenticate
from xaalis.core.db import get_sessionmaker
from xaalis.payments.domain import mask_phone
from xaalis.payments.serializers import INTENT_COLUMNS

MAX_PAGE = 100
SUCCESS_STATUSES = "('succeeded', 'partially_refunded', 'refunded')"

BigInt = strawberry.scalar(
    NewType("BigInt", int),
    name="BigInt",
    description="Entier 64 bits (sommes en XOF).",
    serialize=int,
    parse_value=int,
)


@strawberry.type
class RefundType:
    id: str
    amount: int
    reason: str | None
    created_at: datetime


@strawberry.type
class PaymentEventType:
    old_status: str | None
    new_status: str
    cause: str
    created_at: datetime


@strawberry.type
class PaymentIntentType:
    id: str
    amount: int
    currency: str
    fee: int
    net: int
    status: str
    payer_phone: str
    operator: str | None
    amount_refunded: int
    created_at: datetime
    expires_at: datetime

    @strawberry.field
    async def refunds(self, info: Info[Any, Any]) -> list[RefundType]:
        return await info.context.refunds.load(self.id)  # type: ignore[no-any-return]

    @strawberry.field
    async def events(self, info: Info[Any, Any]) -> list[PaymentEventType]:
        return await info.context.events.load(self.id)  # type: ignore[no-any-return]


@strawberry.type
class DayVolume:
    day: date
    operator: str
    total: int
    succeeded: int
    volume: BigInt  # type: ignore[valid-type]
    net_revenue: BigInt  # type: ignore[valid-type]


@strawberry.type
class OperatorSuccess:
    operator: str
    succeeded: int
    failed: int
    success_rate: float | None  # ratio non monetaire


@strawberry.type
class Revenue:
    gross_volume: BigInt  # type: ignore[valid-type]
    fees: BigInt  # type: ignore[valid-type]
    net: BigInt  # type: ignore[valid-type]
    refunded: BigInt  # type: ignore[valid-type]


@dataclass
class GraphContext(BaseContext):
    principal: Principal
    refunds: DataLoader[str, list[RefundType]]
    events: DataLoader[str, list[PaymentEventType]]


def build_context(principal: Principal) -> GraphContext:
    async def load_refunds(keys: list[str]) -> list[list[RefundType]]:
        async with get_sessionmaker()() as session:
            rows = await session.execute(
                text(
                    "SELECT id, intent_id, amount, reason, created_at FROM refunds "
                    "WHERE intent_id = ANY(:ids) AND merchant_id = :m AND livemode = :l "
                    "ORDER BY id"
                ),
                {"ids": keys, "m": principal.merchant_id, "l": principal.livemode},
            )
            grouped: dict[str, list[RefundType]] = {k: [] for k in keys}
            for r in rows:
                grouped[r.intent_id].append(
                    RefundType(id=r.id, amount=r.amount, reason=r.reason, created_at=r.created_at)
                )
        return [grouped[k] for k in keys]

    async def load_events(keys: list[str]) -> list[list[PaymentEventType]]:
        async with get_sessionmaker()() as session:
            rows = await session.execute(
                text(
                    "SELECT e.intent_id, e.old_status, e.new_status, e.cause, e.created_at "
                    "FROM payment_events e JOIN payment_intents i ON i.id = e.intent_id "
                    "WHERE e.intent_id = ANY(:ids) AND i.merchant_id = :m AND i.livemode = :l "
                    "ORDER BY e.id"
                ),
                {"ids": keys, "m": principal.merchant_id, "l": principal.livemode},
            )
            grouped: dict[str, list[PaymentEventType]] = {k: [] for k in keys}
            for r in rows:
                grouped[r.intent_id].append(
                    PaymentEventType(
                        old_status=r.old_status,
                        new_status=r.new_status,
                        cause=r.cause,
                        created_at=r.created_at,
                    )
                )
        return [grouped[k] for k in keys]

    return GraphContext(
        principal=principal,
        refunds=DataLoader(load_fn=load_refunds),
        events=DataLoader(load_fn=load_events),
    )


@strawberry.type
class Query:
    @strawberry.field
    async def payment_intents(
        self,
        info: Info[Any, Any],
        status: str | None = None,
        first: int = 20,
        after: str | None = None,
    ) -> list[PaymentIntentType]:
        principal: Principal = info.context.principal
        conditions = ["merchant_id = :m", "livemode = :l"]
        params: dict[str, Any] = {
            "m": principal.merchant_id,
            "l": principal.livemode,
            "n": max(1, min(first, MAX_PAGE)),
        }
        if status is not None:
            conditions.append("status = :s")
            params["s"] = status
        if after is not None:
            conditions.append("id < :after")
            params["after"] = after
        async with get_sessionmaker()() as session:
            rows = (
                (
                    await session.execute(
                        text(
                            f"SELECT {INTENT_COLUMNS} FROM payment_intents "  # noqa: S608
                            f"WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT :n"
                        ),
                        params,
                    )
                )
                .mappings()
                .all()
            )
        return [
            PaymentIntentType(
                id=r["id"],
                amount=r["amount"],
                currency=r["currency"],
                fee=r["fee"],
                net=r["net"],
                status=r["status"],
                payer_phone=mask_phone(r["payer_phone"]),
                operator=r["operator"],
                amount_refunded=r["amount_refunded"],
                created_at=r["created_at"],
                expires_at=r["expires_at"],
            )
            for r in rows
        ]

    @strawberry.field
    async def volume_by_day(self, info: Info[Any, Any], days: int = 30) -> list[DayVolume]:
        principal: Principal = info.context.principal
        async with get_sessionmaker()() as session:
            rows = await session.execute(
                text(
                    "SELECT (created_at AT TIME ZONE 'UTC')::date AS day, "
                    "COALESCE(operator, 'none') AS operator, count(*) AS total, "
                    f"count(*) FILTER (WHERE status IN {SUCCESS_STATUSES}) AS succeeded, "  # noqa: S608
                    f"COALESCE(SUM(amount) FILTER (WHERE status IN {SUCCESS_STATUSES}), 0) AS volume, "
                    f"COALESCE(SUM(net) FILTER (WHERE status IN {SUCCESS_STATUSES}), 0) AS net_revenue "
                    "FROM payment_intents WHERE merchant_id = :m AND livemode = :l "
                    "AND created_at >= now() - CAST(:d AS integer) * interval '1 day' "
                    "GROUP BY 1, 2 ORDER BY 1 DESC, 2"
                ),
                {
                    "m": principal.merchant_id,
                    "l": principal.livemode,
                    "d": max(1, min(days, 366)),
                },
            )
            return [
                DayVolume(
                    day=r.day,
                    operator=r.operator,
                    total=r.total,
                    succeeded=r.succeeded,
                    volume=r.volume,
                    net_revenue=r.net_revenue,
                )
                for r in rows
            ]

    @strawberry.field
    async def success_rate(self, info: Info[Any, Any]) -> list[OperatorSuccess]:
        principal: Principal = info.context.principal
        async with get_sessionmaker()() as session:
            rows = await session.execute(
                text(
                    "SELECT operator, "
                    f"count(*) FILTER (WHERE status IN {SUCCESS_STATUSES}) AS succeeded, "  # noqa: S608
                    "count(*) FILTER (WHERE status = 'failed') AS failed "
                    "FROM payment_intents WHERE merchant_id = :m AND livemode = :l "
                    "AND operator IS NOT NULL GROUP BY operator ORDER BY operator"
                ),
                {"m": principal.merchant_id, "l": principal.livemode},
            )
            return [
                OperatorSuccess(
                    operator=r.operator,
                    succeeded=r.succeeded,
                    failed=r.failed,
                    success_rate=(r.succeeded / (r.succeeded + r.failed))
                    if r.succeeded + r.failed
                    else None,
                )
                for r in rows
            ]

    @strawberry.field
    async def net_revenue(self, info: Info[Any, Any], days: int = 30) -> Revenue:
        principal: Principal = info.context.principal
        async with get_sessionmaker()() as session:
            row = (
                await session.execute(
                    text(
                        f"SELECT COALESCE(SUM(amount) FILTER (WHERE status IN {SUCCESS_STATUSES}), 0) "  # noqa: S608
                        "AS gross, "
                        f"COALESCE(SUM(fee) FILTER (WHERE status IN {SUCCESS_STATUSES}), 0) AS fees, "
                        f"COALESCE(SUM(net) FILTER (WHERE status IN {SUCCESS_STATUSES}), 0) AS net, "
                        "COALESCE(SUM(amount_refunded), 0) AS refunded "
                        "FROM payment_intents WHERE merchant_id = :m AND livemode = :l "
                        "AND created_at >= now() - CAST(:d AS integer) * interval '1 day'"
                    ),
                    {
                        "m": principal.merchant_id,
                        "l": principal.livemode,
                        "d": max(1, min(days, 366)),
                    },
                )
            ).one()
        return Revenue(gross_volume=row.gross, fees=row.fees, net=row.net, refunded=row.refunded)


schema = strawberry.Schema(
    query=Query,
    extensions=[lambda: QueryDepthLimiter(max_depth=6)],  # API4 : profondeur bornee
)


async def get_context(
    principal: Annotated[Principal, Depends(authenticate)],
) -> GraphContext:
    return build_context(principal)


graphql_router: GraphQLRouter[Any, Any] = GraphQLRouter(
    schema, context_getter=get_context, graphql_ide=None
)
