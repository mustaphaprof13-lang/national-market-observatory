"""Store validated evidence file metadata.

Revision ID: 20261222_0004
Revises: 20261222_0003
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0004"
down_revision = "20261222_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("evidence_records")}
    if "file_content_type" not in columns:
        op.add_column("evidence_records", sa.Column("file_content_type", sa.String(100), nullable=True))
    if "file_size_bytes" not in columns:
        op.add_column("evidence_records", sa.Column("file_size_bytes", sa.Integer(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("evidence_records")}
    if "file_size_bytes" in columns:
        op.drop_column("evidence_records", "file_size_bytes")
    if "file_content_type" in columns:
        op.drop_column("evidence_records", "file_content_type")
