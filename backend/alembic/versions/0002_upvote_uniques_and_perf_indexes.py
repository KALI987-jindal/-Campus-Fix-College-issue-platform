"""Add upvote composite unique constraints and core query indexes.

Revision ID: 0002_upvote_uniques_and_indexes
Revises: 0001_initial_schema
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op


revision: str = "0002_upvote_uniques_and_indexes"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Rebuild upvotes & suggestion_upvotes in batch mode on SQLite so composite UNIQUE
    # constraints are persisted while preserving all existing rows and FKs.
    with op.batch_alter_table("upvotes", recreate="always") as batch_op:
        batch_op.create_unique_constraint("uq_upvote_issue_user", ["issue_id", "user_id"])

    with op.batch_alter_table("suggestion_upvotes", recreate="always") as batch_op:
        batch_op.create_unique_constraint(
            "uq_suggestion_upvote_user", ["suggestion_id", "user_id"]
        )

    # High-priority indexes directly supporting active router/scoping queries
    op.create_index(
        "ix_issues_academic_department_id", "issues", ["academic_department_id"], unique=False
    )
    op.create_index("ix_issues_status", "issues", ["status"], unique=False)
    op.create_index(
        "ix_issues_assigned_technician_id", "issues", ["assigned_technician_id"], unique=False
    )
    op.create_index("ix_comments_issue_id", "comments", ["issue_id"], unique=False)
    op.create_index("ix_proof_photos_issue_id", "proof_photos", ["issue_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_proof_photos_issue_id", table_name="proof_photos")
    op.drop_index("ix_comments_issue_id", table_name="comments")
    op.drop_index("ix_issues_assigned_technician_id", table_name="issues")
    op.drop_index("ix_issues_status", table_name="issues")
    op.drop_index("ix_issues_academic_department_id", table_name="issues")

    with op.batch_alter_table("suggestion_upvotes", recreate="always") as batch_op:
        batch_op.drop_constraint("uq_suggestion_upvote_user", type_="unique")

    with op.batch_alter_table("upvotes", recreate="always") as batch_op:
        batch_op.drop_constraint("uq_upvote_issue_user", type_="unique")
