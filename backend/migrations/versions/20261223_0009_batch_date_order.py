"""Reject impossible batch date ranges at database level.

Revision ID: 20261223_0009
Revises: 20261223_0008
"""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0009"
down_revision = "20261223_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE FUNCTION enforce_batch_date_order() RETURNS trigger AS $$
        BEGIN
            IF NEW.production_date IS NOT NULL
               AND NEW.expiry_date IS NOT NULL
               AND NEW.expiry_date < NEW.production_date THEN
                RAISE EXCEPTION 'batch expiry_date cannot precede production_date'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_batch_enforce_date_order
        BEFORE INSERT OR UPDATE OF production_date, expiry_date ON batches
        FOR EACH ROW EXECUTE FUNCTION enforce_batch_date_order()
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_batch_enforce_date_order ON batches"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS enforce_batch_date_order()"))
