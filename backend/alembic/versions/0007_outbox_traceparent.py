"""Add traceparent column to indexing_jobs for OpenTelemetry trace linking

Revision ID: 0007_outbox_traceparent
Revises: 0006_eval_runs
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_outbox_traceparent"
down_revision: Union[str, None] = "0006_eval_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("indexing_jobs", sa.Column("traceparent", sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column("indexing_jobs", "traceparent")
