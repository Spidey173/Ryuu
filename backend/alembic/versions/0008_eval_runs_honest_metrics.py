"""Separate retrieval vs generation eval metrics and scope eval_runs by user_id

Revision ID: 0008_eval_runs_honest_metrics
Revises: 0007_outbox_traceparent
Create Date: 2026-12-05

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_eval_runs_honest_metrics"
down_revision: Union[str, None] = "0007_outbox_traceparent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Make generation-quality and legacy columns nullable so retrieval-only runs never fabricate them
    op.alter_column("eval_runs", "faithfulness", existing_type=sa.Float(), nullable=True)
    op.alter_column("eval_runs", "answer_relevance", existing_type=sa.Float(), nullable=True)
    op.alter_column("eval_runs", "context_precision", existing_type=sa.Float(), nullable=True)

    # Add ownership and honest retrieval / verifier / backend metadata columns
    op.add_column("eval_runs", sa.Column("user_id", sa.String(), nullable=True))
    op.create_foreign_key(
        "fk_eval_runs_user_id_users",
        "eval_runs",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_eval_runs_user_id", "eval_runs", ["user_id"], unique=False)

    op.add_column(
        "eval_runs",
        sa.Column("eval_type", sa.String(), nullable=False, server_default="retrieval_only"),
    )
    op.add_column(
        "eval_runs",
        sa.Column("retrieval_backend", sa.String(), nullable=False, server_default="offline"),
    )
    op.add_column("eval_runs", sa.Column("chunk_precision_at_3", sa.Float(), nullable=True))
    op.add_column("eval_runs", sa.Column("negative_rejection_rate", sa.Float(), nullable=True))
    op.add_column("eval_runs", sa.Column("verifier_precision", sa.Float(), nullable=True))
    op.add_column("eval_runs", sa.Column("verifier_recall", sa.Float(), nullable=True))
    op.add_column("eval_runs", sa.Column("verifier_f1", sa.Float(), nullable=True))

    # Preserve historical retrieval measurements cleanly:
    # legacy `context_precision` was chunk-level precision@3, whereas legacy `faithfulness` and
    # `answer_relevance` were misleading aliases for chunk precision and recall@3 respectively.
    op.execute(
        sa.text(
            "UPDATE eval_runs "
            "SET chunk_precision_at_3 = context_precision, "
            "    faithfulness = NULL, "
            "    answer_relevance = NULL "
            "WHERE chunk_precision_at_3 IS NULL"
        )
    )


def downgrade() -> None:
    # Restore non-null values for legacy columns before re-enforcing NOT NULL
    op.execute(
        sa.text(
            "UPDATE eval_runs "
            "SET context_precision = COALESCE(context_precision, chunk_precision_at_3, 0.0), "
            "    faithfulness = COALESCE(faithfulness, chunk_precision_at_3, 0.0), "
            "    answer_relevance = COALESCE(answer_relevance, recall_at_3, 0.0)"
        )
    )

    op.drop_column("eval_runs", "verifier_f1")
    op.drop_column("eval_runs", "verifier_recall")
    op.drop_column("eval_runs", "verifier_precision")
    op.drop_column("eval_runs", "negative_rejection_rate")
    op.drop_column("eval_runs", "chunk_precision_at_3")
    op.drop_column("eval_runs", "retrieval_backend")
    op.drop_column("eval_runs", "eval_type")

    op.drop_index("ix_eval_runs_user_id", table_name="eval_runs")
    op.drop_constraint("fk_eval_runs_user_id_users", "eval_runs", type_="foreignkey")
    op.drop_column("eval_runs", "user_id")

    op.alter_column("eval_runs", "context_precision", existing_type=sa.Float(), nullable=False)
    op.alter_column("eval_runs", "answer_relevance", existing_type=sa.Float(), nullable=False)
    op.alter_column("eval_runs", "faithfulness", existing_type=sa.Float(), nullable=False)
