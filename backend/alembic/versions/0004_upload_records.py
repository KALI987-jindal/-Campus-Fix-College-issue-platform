"""Add upload_records table for upload ownership, checksums, and issue association.

Revision ID: 0004_upload_records
Revises: 0003_revoked_tokens
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_upload_records"
down_revision: Union[str, Sequence[str], None] = "0003_revoked_tokens"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "upload_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("upload_uuid", sa.String(length=36), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by_user_id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=True),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_upload_records_id", "upload_records", ["id"], unique=False)
    op.create_index("ix_upload_records_upload_uuid", "upload_records", ["upload_uuid"], unique=True)
    op.create_index("ix_upload_records_stored_filename", "upload_records", ["stored_filename"], unique=True)
    op.create_index("ix_upload_records_sha256_checksum", "upload_records", ["sha256_checksum"], unique=False)
    op.create_index("ix_upload_records_uploaded_by_user_id", "upload_records", ["uploaded_by_user_id"], unique=False)
    op.create_index("ix_upload_records_issue_id", "upload_records", ["issue_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_upload_records_issue_id", table_name="upload_records")
    op.drop_index("ix_upload_records_uploaded_by_user_id", table_name="upload_records")
    op.drop_index("ix_upload_records_sha256_checksum", table_name="upload_records")
    op.drop_index("ix_upload_records_stored_filename", table_name="upload_records")
    op.drop_index("ix_upload_records_upload_uuid", table_name="upload_records")
    op.drop_index("ix_upload_records_id", table_name="upload_records")
    op.drop_table("upload_records")
