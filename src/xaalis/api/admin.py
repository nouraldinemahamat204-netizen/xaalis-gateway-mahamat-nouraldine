from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.api.common import PROBLEMS, ObjectId
from xaalis.api.schemas import (
    ApiKeysOut,
    LedgerHealthOut,
    MerchantCreate,
    MerchantOut,
    ReconciliationAccepted,
    ReconciliationReport,
    ReconciliationRequest,
    SettlementRequest,
)
from xaalis.core.auth import AdminPrincipal, require_admin
from xaalis.core.db import get_session, get_sessionmaker
from xaalis.core.errors import ProblemError
from xaalis.ledger import service as ledger
from xaalis.merchants.service import create_live_environment, create_merchant
from xaalis.payments.funds import settle
from xaalis.reconciliation import service as recon

router = APIRouter(prefix="/v1/admin", tags=["admin"])
Admin = Annotated[AdminPrincipal, Depends(require_admin)]
Session = Annotated[AsyncSession, Depends(get_session)]


class MerchantSummary(BaseModel):
    id: str
    name: str
    environments: list[str]


class SettlementOut(BaseModel):
    as_of: str
    settled_intents: int
    amount_moved: int


@router.post("/merchants", status_code=201, response_model=MerchantOut, responses=PROBLEMS)
async def post_merchant(body: MerchantCreate, _admin: Admin, session: Session) -> MerchantOut:
    """Cree un marchand et renvoie ses cles test (la cle secrete n'est montree qu'une fois)."""
    created = await create_merchant(session, body.name)
    await session.commit()  # avant l'envoi de la reponse
    return MerchantOut(
        id=created.id,
        name=created.name,
        api_keys=ApiKeysOut(
            livemode=created.keys.livemode,
            publishable_key=created.keys.publishable_key,
            secret_key=created.keys.secret_key,
        ),
    )


@router.get("/merchants", response_model=list[MerchantSummary], responses=PROBLEMS)
async def list_merchants(
    _admin: Admin, session: Session, limit: Annotated[int, Query(ge=1)] = 50
) -> list[MerchantSummary]:
    rows = await session.execute(
        text(
            "SELECT m.id, m.name, "
            "array_agg(CASE WHEN e.livemode THEN 'live' ELSE 'test' END ORDER BY e.livemode) AS envs "
            "FROM merchants m LEFT JOIN merchant_environments e ON e.merchant_id = m.id "
            "GROUP BY m.id, m.name ORDER BY m.id DESC LIMIT :n"
        ),
        {"n": min(limit, 100)},
    )
    return [
        MerchantSummary(id=r.id, name=r.name, environments=[e for e in r.envs if e]) for r in rows
    ]


@router.post(
    "/merchants/{merchant_id}/live-environment",
    status_code=201,
    response_model=ApiKeysOut,
    responses=PROBLEMS,
    summary="Active l'environnement live d'un marchand (cles live, une seule fois)",
)
async def post_live_environment(
    merchant_id: ObjectId, _admin: Admin, session: Session
) -> ApiKeysOut:
    keys = await create_live_environment(session, merchant_id)
    await session.commit()
    return ApiKeysOut(
        livemode=True, publishable_key=keys.publishable_key, secret_key=keys.secret_key
    )


@router.get("/ledger/health", response_model=LedgerHealthOut, responses=PROBLEMS)
async def ledger_health(_admin: Admin, session: Session) -> LedgerHealthOut:
    """Invariant XG-16 : somme des ecritures = 0, globalement et par transaction."""
    result = await ledger.health(session)
    counts = (
        await session.execute(
            text(
                "SELECT (SELECT count(*) FROM ledger_entries) AS entries, "
                "(SELECT count(*) FROM ledger_transactions) AS transactions"
            )
        )
    ).one()
    return LedgerHealthOut(
        balanced=bool(result["balanced"]),
        total=int(result["total"]),
        unbalanced_tx=int(result["unbalanced_tx"]),
        entries=counts.entries,
        transactions=counts.transactions,
    )


async def run_reconciliation_job(day_iso: str, statements: dict[str, str] | None) -> None:
    """Tache d'arriere-plan : session propre, echec enregistre dans le run."""
    day = datetime.fromisoformat(day_iso).date()
    try:
        async with get_sessionmaker()() as session, session.begin():
            await recon.run_reconciliation(session, day, statements)
    except Exception as exc:
        async with get_sessionmaker()() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE reconciliation_runs SET status = 'failed', error = :e, "
                    "finished_at = now() WHERE run_date = :d"
                ),
                {"e": str(getattr(exc, "detail", None) or exc)[:500], "d": day},
            )


@router.post(
    "/reconciliations",
    status_code=202,
    response_model=ReconciliationAccepted,
    responses=PROBLEMS,
    summary="Lance le rapprochement d'une date",
)
async def post_reconciliation(
    body: ReconciliationRequest,
    background: BackgroundTasks,
    _admin: Admin,
    session: Session,
) -> ReconciliationAccepted:
    await session.execute(
        text(
            "INSERT INTO reconciliation_runs (run_date, status) VALUES (:d, 'pending') "
            "ON CONFLICT (run_date) DO UPDATE SET status = 'pending', error = NULL, "
            "started_at = now(), finished_at = NULL"
        ),
        {"d": body.date},
    )
    await session.commit()
    background.add_task(run_reconciliation_job, body.date.isoformat(), body.statements)
    return ReconciliationAccepted(date=body.date, status="pending")


@router.get(
    "/reconciliations/{day}",
    response_model=ReconciliationReport,
    responses={200: {"content": {"text/csv": {}}}, **PROBLEMS},
    summary="Rapport d'ecarts (JSON, ou CSV avec ?format=csv)",
)
async def get_reconciliation(
    day: str,
    _admin: Admin,
    session: Session,
    format: Literal["json", "csv"] = "json",  # noqa: A002
) -> Response:
    try:
        parsed = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC).date()
    except ValueError:
        raise ProblemError(
            422, "validation_error", "Validation error", "Date AAAA-MM-JJ."
        ) from None
    report = await recon.get_report(session, parsed)
    if report is None:
        raise ProblemError(404, "not_found", "Not found", "Aucun rapprochement pour cette date.")
    if format == "csv":
        return PlainTextResponse(recon.report_to_csv(report), media_type="text/csv")
    return Response(
        ReconciliationReport.model_validate(report).model_dump_json(), media_type="application/json"
    )


@router.post(
    "/settlements",
    response_model=SettlementOut,
    responses=PROBLEMS,
    summary="Reglement T+1 : pending -> available pour les paiements rapproches",
)
async def post_settlement(
    body: SettlementRequest, _admin: Admin, session: Session
) -> SettlementOut:
    as_of = body.date or datetime.now(UTC).date()
    result = await settle(session, as_of)
    await session.commit()
    return SettlementOut(as_of=as_of.isoformat(), **result)
