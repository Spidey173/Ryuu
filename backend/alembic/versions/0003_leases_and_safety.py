"""Add expiring worker leases (locked_until, worker_id) to indexing_jobs

Revision ID: 0003_leases_and_safety
Revises: 0002_production_upgrade
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_leases_and_safety"
down_revision: Union[str, None] = "0002_production_upgrade"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("indexing_jobs", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("indexing_jobs", sa.Column("worker_id", sa.String(), nullable=True))
    op.create_index(
        "ix_indexing_jobs_processing_lease",
        "indexing_jobs",
        ["status", "locked_until"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_indexing_jobs_processing_lease", table_name="indexing_jobs")
    op.drop_column("indexing_jobs", "worker_id")
    op.drop_column("indexing_jobs", "locked_until")
