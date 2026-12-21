"""Create the initial National Market Observatory schema.

Revision ID: 20261221_0001
Revises:
Create Date: 2026-12-21
"""
from alembic import op

from app.db.session import Base
from app import models  # noqa: F401 - register all mapped tables

revision = "20261221_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # create_all(checkfirst=True) also supports databases whose tables were
    # already created by the previous development bootstrap.
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
