"""Grand livre en partie double : tables, immuabilite, equilibre differe.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ledger_transactions (
            id          text PRIMARY KEY,
            kind        text NOT NULL,
            ref         text,
            livemode    boolean NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # Convention : montant signe, debit > 0, credit < 0. Somme d'une transaction = 0.
    op.execute(
        """
        CREATE TABLE ledger_entries (
            id          bigserial PRIMARY KEY,
            tx_id       text NOT NULL REFERENCES ledger_transactions(id),
            account     text NOT NULL,
            amount      bigint NOT NULL CHECK (amount <> 0),
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_ledger_entries_account ON ledger_entries (account)")
    op.execute("CREATE INDEX ix_ledger_entries_tx ON ledger_entries (tx_id)")

    # Immuabilite (XG-16) : ni UPDATE, ni DELETE, ni TRUNCATE.
    op.execute(
        """
        CREATE FUNCTION forbid_ledger_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'ledger is immutable (% on %)', TG_OP, TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in ("ledger_entries", "ledger_transactions"):
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_update_delete
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION forbid_ledger_mutation()
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER {table}_no_truncate
            BEFORE TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION forbid_ledger_mutation()
            """
        )

    # Equilibre verifie au COMMIT (contrainte differee) : la somme des ecritures
    # d'une transaction doit valoir 0, sinon toute la transaction SQL est annulee.
    op.execute(
        """
        CREATE FUNCTION check_ledger_tx_balanced() RETURNS trigger AS $$
        BEGIN
            IF (
                SELECT COALESCE(sum(amount), 0) FROM ledger_entries WHERE tx_id = NEW.tx_id
            ) <> 0 THEN
                RAISE EXCEPTION 'unbalanced ledger transaction %', NEW.tx_id;
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER ledger_entries_balanced
        AFTER INSERT ON ledger_entries
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION check_ledger_tx_balanced()
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE ledger_entries")
    op.execute("DROP TABLE ledger_transactions")
    op.execute("DROP FUNCTION check_ledger_tx_balanced()")
    op.execute("DROP FUNCTION forbid_ledger_mutation()")
