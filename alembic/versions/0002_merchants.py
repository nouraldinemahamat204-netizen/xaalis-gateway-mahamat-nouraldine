"""Marchands, environnements test/live et cles secretes hachees.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE merchants (
            id          text PRIMARY KEY,
            name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # Un marchand a deux environnements etanches (XG-12). La cle publique est stable.
    op.execute(
        """
        CREATE TABLE merchant_environments (
            merchant_id text NOT NULL REFERENCES merchants(id),
            livemode    boolean NOT NULL,
            public_key  text NOT NULL UNIQUE,
            created_at  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (merchant_id, livemode)
        )
        """
    )
    # Seule l'empreinte HMAC-SHA256(pepper, cle) est stockee, jamais la cle (API2).
    # `lookup` (8 hex, non secret) retrouve la ligne ; la comparaison se fait en temps constant.
    op.execute(
        """
        CREATE TABLE api_secret_keys (
            id          text PRIMARY KEY,
            merchant_id text NOT NULL,
            livemode    boolean NOT NULL,
            lookup      text NOT NULL UNIQUE,
            secret_hash text NOT NULL UNIQUE CHECK (length(secret_hash) = 64),
            created_at  timestamptz NOT NULL DEFAULT now(),
            expires_at  timestamptz,
            revoked_at  timestamptz,
            FOREIGN KEY (merchant_id, livemode)
                REFERENCES merchant_environments (merchant_id, livemode)
        )
        """
    )
    op.execute("CREATE INDEX ix_api_secret_keys_env ON api_secret_keys (merchant_id, livemode)")


def downgrade() -> None:
    op.execute("DROP TABLE api_secret_keys")
    op.execute("DROP TABLE merchant_environments")
    op.execute("DROP TABLE merchants")
