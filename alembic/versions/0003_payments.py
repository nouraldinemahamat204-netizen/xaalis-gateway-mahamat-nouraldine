"""Intents de paiement, historique, idempotence, callbacks operateurs, alertes.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STATUSES = (
    "'created','processing','succeeded','failed','canceled','expired',"
    "'partially_refunded','refunded'"
)


def upgrade() -> None:
    # Les contraintes d'integrite vivent aussi en base (XG-01, XG-02, XG-03, XG-04/05, XG-09).
    op.execute(
        rf"""
        CREATE TABLE payment_intents (
            id               text PRIMARY KEY,
            merchant_id      text NOT NULL REFERENCES merchants(id),
            livemode         boolean NOT NULL,
            amount           bigint NOT NULL CHECK (amount BETWEEN 100 AND 2000000),
            currency         text NOT NULL CHECK (currency = 'XOF'),
            fee              bigint NOT NULL CHECK (fee BETWEEN 100 AND 5000),
            net              bigint NOT NULL,
            status           text NOT NULL CHECK (status IN ({STATUSES})),
            payer_phone      text NOT NULL CHECK (payer_phone ~ '^\+2217[0-9]{{8}}$'),
            operator         text CHECK (operator IN ('gopay','teranga','ndiaga')),
            operator_ref     text,
            amount_refunded  bigint NOT NULL DEFAULT 0
                             CHECK (amount_refunded >= 0 AND amount_refunded <= amount),
            metadata         jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            expires_at       timestamptz NOT NULL,
            succeeded_at     timestamptz,
            reconciled       boolean NOT NULL DEFAULT false,
            settled_at       timestamptz,
            CHECK (net = amount - fee)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_intents_merchant ON payment_intents (merchant_id, livemode, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_intents_open_expiry ON payment_intents (expires_at) "
        "WHERE status IN ('created','processing')"
    )
    op.execute(
        "CREATE INDEX ix_intents_payer_processing ON payment_intents (payer_phone) "
        "WHERE status = 'processing'"
    )

    op.execute(
        """
        CREATE TABLE payment_events (
            id          bigserial PRIMARY KEY,
            intent_id   text NOT NULL REFERENCES payment_intents(id),
            old_status  text,
            new_status  text NOT NULL,
            cause       text NOT NULL,
            actor       text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_payment_events_intent ON payment_events (intent_id, id)")

    # Cles d'idempotence stockees en base, conservees 24 h (purge par le worker).
    op.execute(
        """
        CREATE TABLE idempotency_keys (
            merchant_id      text NOT NULL,
            livemode         boolean NOT NULL,
            key              text NOT NULL CHECK (length(key) BETWEEN 1 AND 255),
            request_hash     text NOT NULL,
            response_status  integer,
            response_body    text,
            created_at       timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (merchant_id, livemode, key)
        )
        """
    )
    op.execute("CREATE INDEX ix_idempotency_created ON idempotency_keys (created_at)")

    # Deduplication des callbacks : reference operateur unique.
    op.execute(
        """
        CREATE TABLE operator_callbacks (
            id            bigserial PRIMARY KEY,
            operator      text NOT NULL,
            operator_ref  text NOT NULL,
            intent_id     text,
            status        text NOT NULL,
            payload       text NOT NULL,
            outcome       text NOT NULL DEFAULT 'received',
            received_at   timestamptz NOT NULL DEFAULT now(),
            UNIQUE (operator, operator_ref)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE reconciliation_alerts (
            id          bigserial PRIMARY KEY,
            kind        text NOT NULL,
            intent_id   text,
            operator    text,
            detail      text,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE reconciliation_alerts")
    op.execute("DROP TABLE operator_callbacks")
    op.execute("DROP TABLE idempotency_keys")
    op.execute("DROP TABLE payment_events")
    op.execute("DROP TABLE payment_intents")
