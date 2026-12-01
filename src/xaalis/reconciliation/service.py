"""Rapprochement (lot 6) : releves CSV des operateurs vs grand livre, avec Polars (ADR 0007 :
jointure externe + agregats en colonnes, sans boucle Python sur les lignes).

Format de releve (colonnes) : operator,operator_ref,reference,amount,currency,status,timestamp
`reference` = identifiant de l'intent cote Xaalis. Seules les lignes status=success comptent.
"""

import csv
import io
from datetime import date
from typing import Any

import httpx
import polars as pl
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xaalis.core.errors import ProblemError
from xaalis.payments.operator_client import get_http_client

log = structlog.get_logger()

KINDS = ("missing_in_ledger", "missing_in_statement", "amount_mismatch", "duplicate")
STATEMENT_COLUMNS = ("operator", "operator_ref", "reference", "amount", "currency", "status")
_ALIASES = {"ref": "operator_ref", "intent_id": "reference", "amount_xof": "amount"}

STMT_SCHEMA: dict[str, Any] = {
    "operator": pl.Utf8,
    "operator_ref": pl.Utf8,
    "reference": pl.Utf8,
    "statement_amount": pl.Int64,
}
LEDGER_SCHEMA: dict[str, Any] = {
    "operator": pl.Utf8,
    "reference": pl.Utf8,
    "operator_ref_ledger": pl.Utf8,
    "ledger_amount": pl.Int64,
}


def parse_statement(csv_text: str, default_operator: str | None = None) -> pl.DataFrame:
    """Parse un releve CSV. Leve 422 si le format est invalide."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if reader.fieldnames is None:
        return pl.DataFrame(schema=STMT_SCHEMA)
    mapping = {
        name: _ALIASES.get(name.strip().lower(), name.strip().lower()) for name in reader.fieldnames
    }
    rows: list[dict[str, Any]] = []
    for raw in reader:
        line = {mapping[k]: (v or "").strip() for k, v in raw.items() if k in mapping}
        operator = line.get("operator") or default_operator
        reference = line.get("reference", "")
        amount = line.get("amount", "")
        if not operator or not reference or not amount.lstrip("-").isdigit():
            raise ProblemError(
                422, "invalid_statement", "Invalid statement", f"Ligne invalide : {raw!r}"
            )
        if line.get("status", "success").lower() != "success":
            continue
        rows.append(
            {
                "operator": operator,
                "operator_ref": line.get("operator_ref", ""),
                "reference": reference,
                "statement_amount": int(amount),
            }
        )
    return pl.DataFrame(rows, schema=STMT_SCHEMA)


def compare(ledger: pl.DataFrame, statement: pl.DataFrame) -> pl.DataFrame:
    """Retourne les ecarts : colonnes kind, operator, reference, operator_ref,
    ledger_amount, statement_amount, detail."""
    duplicates = (
        statement.group_by(["operator", "reference"])
        .agg(
            pl.len().alias("n"), pl.col("operator_ref").first(), pl.col("statement_amount").first()
        )
        .filter(pl.col("n") > 1)
        .select(
            pl.lit("duplicate").alias("kind"),
            "operator",
            "reference",
            "operator_ref",
            pl.lit(None, dtype=pl.Int64).alias("ledger_amount"),
            "statement_amount",
            ("ligne presente " + pl.col("n").cast(pl.Utf8) + " fois").alias("detail"),
        )
    )
    unique = statement.unique(subset=["operator", "reference"], keep="first", maintain_order=True)
    joined = ledger.join(unique, on=["operator", "reference"], how="full", coalesce=True)
    kind = (
        pl.when(pl.col("statement_amount").is_null())
        .then(pl.lit("missing_in_statement"))
        .when(pl.col("ledger_amount").is_null())
        .then(pl.lit("missing_in_ledger"))
        .when(pl.col("ledger_amount") != pl.col("statement_amount"))
        .then(pl.lit("amount_mismatch"))
        .otherwise(pl.lit(None, dtype=pl.Utf8))
        .alias("kind")
    )
    mismatches = (
        joined.with_columns(kind)
        .filter(pl.col("kind").is_not_null())
        .select(
            "kind",
            "operator",
            "reference",
            pl.coalesce("operator_ref", "operator_ref_ledger").alias("operator_ref"),
            "ledger_amount",
            "statement_amount",
            pl.lit("").alias("detail"),
        )
    )
    return pl.concat([mismatches, duplicates], how="vertical_relaxed").sort(
        ["kind", "operator", "reference"]
    )


async def fetch_statements(day: date) -> dict[str, str]:
    """Telecharge le releve du jour (tous operateurs) depuis le simulateur."""
    try:
        response = await get_http_client().get(f"/statements/{day.isoformat()}.csv")
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ProblemError(
            502, "statement_unavailable", "Statement unavailable", f"Releve indisponible : {exc}"
        ) from exc
    return {"*": response.text}


async def run_reconciliation(
    session: AsyncSession, day: date, statements: dict[str, str] | None = None
) -> dict[str, int]:
    """Compare le grand livre et les releves du jour `day`, enregistre le rapport et marque les
    intents sans ecart (`reconciled`), condition necessaire du reglement T+1."""
    await session.execute(
        text(
            "INSERT INTO reconciliation_runs (run_date, status) VALUES (:d, 'running') "
            "ON CONFLICT (run_date) DO UPDATE SET status = 'running', started_at = now(), "
            "finished_at = NULL, error = NULL"
        ),
        {"d": day},
    )
    await session.execute(
        text("DELETE FROM reconciliation_discrepancies WHERE run_date = :d"), {"d": day}
    )

    sources = statements if statements is not None else await fetch_statements(day)
    frames = [
        parse_statement(csv_text, None if operator == "*" else operator)
        for operator, csv_text in sources.items()
    ]
    statement = (
        pl.concat(frames, how="vertical_relaxed") if frames else pl.DataFrame(schema=STMT_SCHEMA)
    )

    rows = (
        await session.execute(
            text(
                "SELECT id, operator, operator_ref, amount FROM payment_intents "
                "WHERE succeeded_at IS NOT NULL "
                "AND (succeeded_at AT TIME ZONE 'UTC')::date = :d"
            ),
            {"d": day},
        )
    ).all()
    ledger = pl.DataFrame(
        [
            {
                "operator": r.operator,
                "reference": r.id,
                "operator_ref_ledger": r.operator_ref or "",
                "ledger_amount": r.amount,
            }
            for r in rows
        ],
        schema=LEDGER_SCHEMA,
    )

    gaps = compare(ledger, statement)
    for gap in gaps.iter_rows(named=True):
        await session.execute(
            text(
                "INSERT INTO reconciliation_discrepancies (run_date, kind, operator, intent_id, "
                "operator_ref, ledger_amount, statement_amount, detail) "
                "VALUES (:d, :k, :o, :i, :r, :la, :sa, :det)"
            ),
            {
                "d": day,
                "k": gap["kind"],
                "o": gap["operator"],
                "i": gap["reference"] if gap["reference"].startswith("pi_") else None,
                "r": gap["operator_ref"] or None,
                "la": gap["ledger_amount"],
                "sa": gap["statement_amount"],
                "det": gap["detail"] or None,
            },
        )

    bad_refs = set(gaps["reference"].to_list())
    clean_ids = [r.id for r in rows if r.id not in bad_refs]
    if clean_ids:
        await session.execute(
            text("UPDATE payment_intents SET reconciled = true WHERE id = ANY(:ids)"),
            {"ids": clean_ids},
        )
    bad_ids = [r.id for r in rows if r.id in bad_refs]
    if bad_ids:
        await session.execute(
            text("UPDATE payment_intents SET reconciled = false WHERE id = ANY(:ids)"),
            {"ids": bad_ids},
        )

    late = (
        await session.execute(
            text(
                "SELECT count(*) FROM reconciliation_alerts "
                "WHERE kind = 'late_callback' AND created_at::date = :d"
            ),
            {"d": day},
        )
    ).scalar_one()
    summary: dict[str, int] = {kind: 0 for kind in KINDS}
    for kind_value in gaps["kind"].to_list():
        summary[kind_value] += 1
    summary["matched"] = len(clean_ids)
    summary["ledger_lines"] = len(rows)
    summary["statement_lines"] = statement.height
    summary["late_callbacks"] = int(late)
    import json

    await session.execute(
        text(
            "UPDATE reconciliation_runs SET status = 'completed', finished_at = now(), "
            "summary = CAST(:s AS jsonb) WHERE run_date = :d"
        ),
        {"s": json.dumps(summary), "d": day},
    )
    log.info("reconciliation.completed", date=day.isoformat(), **summary)
    return summary


async def get_report(session: AsyncSession, day: date) -> dict[str, Any] | None:
    run = (
        (
            await session.execute(
                text(
                    "SELECT run_date, status, summary, error, started_at, finished_at "
                    "FROM reconciliation_runs WHERE run_date = :d"
                ),
                {"d": day},
            )
        )
        .mappings()
        .first()
    )
    if run is None:
        return None
    gaps = (
        (
            await session.execute(
                text(
                    "SELECT kind, operator, intent_id, operator_ref, ledger_amount, "
                    "statement_amount, detail FROM reconciliation_discrepancies "
                    "WHERE run_date = :d ORDER BY kind, operator, intent_id, id"
                ),
                {"d": day},
            )
        )
        .mappings()
        .all()
    )
    return {
        "date": run["run_date"].isoformat(),
        "status": run["status"],
        "summary": run["summary"] or {},
        "error": run["error"],
        "discrepancies": [dict(g) for g in gaps],
    }


def report_to_csv(report: dict[str, Any]) -> str:
    out = io.StringIO()
    columns = (
        "kind",
        "operator",
        "intent_id",
        "operator_ref",
        "ledger_amount",
        "statement_amount",
        "detail",
    )
    writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for gap in report["discrepancies"]:
        writer.writerow({c: ("" if gap.get(c) is None else gap[c]) for c in columns})
    return out.getvalue()
