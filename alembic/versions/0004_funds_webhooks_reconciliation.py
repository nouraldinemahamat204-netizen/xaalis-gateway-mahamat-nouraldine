"""Remboursements, virements, webhooks (outbox), rapprochement.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE refunds (
            id           text PRIMARY KEY,
            intent_id    text NOT NULL REFERENCES payment_intents(id),
            merchant_id  text NOT NULL REFERENCES merchants(id),
            livemode     boolean NOT NULL,
            amount       bigint NOT NULL CHECK (amount > 0),
            reason       text,
            status       text NOT NULL DEFAULT 'succeeded',
            ledger_tx_id text REFERENCES ledger_transactions(id),
            created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_refunds_intent ON refunds (intent_id)")

    op.execute(
        """
        CREATE TABLE payouts (
            id           text PRIMARY KEY,
            merchant_id  text NOT NULL REFERENCES merchants(id),
            livemode     boolean NOT NULL,
            amount       bigint NOT NULL CHECK (amount > 0),
            status       text NOT NULL DEFAULT 'paid',
            ledger_tx_id text REFERENCES ledger_transactions(id),
            created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE webhook_endpoints (
            id           text PRIMARY KEY,
            merchant_id  text NOT NULL REFERENCES merchants(id),
            livemode     boolean NOT NULL,
            url          text NOT NULL,
            secret       text NOT NULL,
            events       text[] NOT NULL DEFAULT '{}',
            enabled      boolean NOT NULL DEFAULT true,
            created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_webhook_endpoints_env ON webhook_endpoints (merchant_id, livemode)")

    # Outbox transactionnel : la ligne est ecrite dans la MEME transaction que le changement
    # d'etat ; un rollback supprime donc l'evenement et aucun webhook ne part.
    op.execute(
        """
        CREATE TABLE webhook_events (
            id           text PRIMARY KEY,
            merchant_id  text NOT NULL REFERENCES merchants(id),
            livemode     boolean NOT NULL,
            type         text NOT NULL,
            payload      jsonb NOT NULL,
            request_id   text,
            fanned_out   boolean NOT NULL DEFAULT false,
            created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_webhook_events_pending ON webhook_events (created_at) WHERE NOT fanned_out"
    )
    op.execute(
        "CREATE INDEX ix_webhook_events_merchant ON webhook_events (merchant_id, livemode, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE webhook_deliveries (
            id               bigserial PRIMARY KEY,
            event_id         text NOT NULL REFERENCES webhook_events(id),
            endpoint_id      text NOT NULL REFERENCES webhook_endpoints(id),
            status           text NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending','delivered','dead')),
            attempts         integer NOT NULL DEFAULT 0,
            next_attempt_at  timestamptz NOT NULL DEFAULT now(),
            last_status_code integer,
            last_error       text,
            delivered_at     timestamptz,
            created_at       timestamptz NOT NULL DEFAULT now(),
            UNIQUE (event_id, endpoint_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_webhook_deliveries_due ON webhook_deliveries (next_attempt_at) "
        "WHERE status = 'pending'"
    )

    op.execute(
        """
        CREATE TABLE reconciliation_runs (
            run_date     date PRIMARY KEY,
            status       text NOT NULL CHECK (status IN ('pending','running','completed','failed')),
            summary      jsonb NOT NULL DEFAULT '{}'::jsonb,
            error        text,
            started_at   timestamptz NOT NULL DEFAULT now(),
            finished_at  timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE TABLE reconciliation_discrepancies (
            id               bigserial PRIMARY KEY,
            run_date         date NOT NULL REFERENCES reconciliation_runs(run_date)
                             ON DELETE CASCADE,
            kind             text NOT NULL CHECK (kind IN
                             ('missing_in_ledger','missing_in_statement',
                              'amount_mismatch','duplicate')),
            operator         text NOT NULL,
            intent_id        text,
            operator_ref     text,
            ledger_amount    bigint,
            statement_amount bigint,
            detail           text
        )
        """
    )
    op.execute("CREATE INDEX ix_recon_disc_run ON reconciliation_discrepancies (run_date)")


def downgrade() -> None:
    for table in (
        "reconciliation_discrepancies",
        "reconciliation_runs",
        "webhook_deliveries",
        "webhook_events",
        "webhook_endpoints",
        "payouts",
        "refunds",
    ):
        op.execute(f"DROP TABLE {table}")
