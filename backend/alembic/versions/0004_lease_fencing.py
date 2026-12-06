"""Add lease_token and lease_generation fencing to indexing_jobs

Revision ID: 0004_lease_fencing
Revises: 0003_leases_and_safety
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_lease_fencing"
down_revision: Union[str, None] = "0003_leases_and_safety"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("indexing_jobs", sa.Column("lease_token", sa.String(), nullable=True))
    op.add_column(
        "indexing_jobs",
        sa.Column("lease_generation", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_index("ix_indexing_jobs_lease_token", "indexing_jobs", ["lease_token"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_indexing_jobs_lease_token", table_name="indexing_jobs")
    op.drop_column("indexing_jobs", "lease_generation")
    op.drop_column("indexing_jobs", "lease_token")
