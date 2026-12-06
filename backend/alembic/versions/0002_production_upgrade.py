"""Production upgrade: embedding metadata, durable indexing_jobs outbox, refresh_tokens, AI telemetry

Revision ID: 0002_production_upgrade
Revises: 0001_initial
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_production_upgrade"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Enrich note_embeddings with model/dimension/version/heading metadata & chunk uniqueness
    op.add_column("note_embeddings", sa.Column("heading_path", sa.String(), nullable=True))
    op.add_column(
        "note_embeddings",
        sa.Column(
            "embedding_model",
            sa.String(),
            nullable=False,
            server_default=sa.text("'BAAI/bge-small-en-v1.5'"),
        ),
    )
    op.add_column(
        "note_embeddings",
        sa.Column(
            "embedding_dim",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("384"),
        ),
    )
    op.add_column(
        "note_embeddings",
        sa.Column(
            "note_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )

    # Deduplicate legacy (note_id, chunk_index) rows from 0001_initial before enforcing unique constraint
    op.execute(
        """
        DELETE FROM note_embeddings
        WHERE id IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY note_id, chunk_index
                           ORDER BY created_at DESC NULLS LAST, id DESC
                       ) AS rn
                FROM note_embeddings
            ) ranked
            WHERE ranked.rn > 1
        )
        """
    )

    op.create_unique_constraint(
        "uq_note_embeddings_note_chunk",
        "note_embeddings",
        ["note_id", "chunk_index"],
    )
    op.create_index(
        "ix_note_embeddings_user_model",
        "note_embeddings",
        ["user_id", "embedding_model"],
        unique=False,
    )

    # 2. Enrich ai_generations with prompt version, model name, token & latency telemetry
    op.add_column(
        "ai_generations",
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "ai_generations",
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("ai_generations", sa.Column("prompt_version", sa.String(), nullable=True))
    op.add_column("ai_generations", sa.Column("model_name", sa.String(), nullable=True))
    op.add_column("ai_generations", sa.Column("latency_ms", sa.Integer(), nullable=True))

    # 3. Create durable PostgreSQL transactional-outbox indexing_jobs table
    op.create_table(
        "indexing_jobs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("note_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("target_version", sa.Integer(), nullable=False),
        sa.Column("embedding_model", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_indexing_jobs_note_id", "indexing_jobs", ["note_id"], unique=False)
    op.create_index("ix_indexing_jobs_user_id", "indexing_jobs", ["user_id"], unique=False)
    op.create_index("ix_indexing_jobs_status", "indexing_jobs", ["status"], unique=False)
    op.create_index("ix_indexing_jobs_status_next_run", "indexing_jobs", ["status", "next_run_at"], unique=False)
    op.create_index(
        "ix_indexing_jobs_user_note_status", "indexing_jobs", ["user_id", "note_id", "status"], unique=False
    )

    # 4. Create rotating refresh_tokens table
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("family_id", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"], unique=False)
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"], unique=False)
    op.create_index("ix_refresh_tokens_user_family", "refresh_tokens", ["user_id", "family_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_refresh_tokens_user_family", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_token_hash", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")

    op.drop_index("ix_indexing_jobs_user_note_status", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_status_next_run", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_status", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_user_id", table_name="indexing_jobs")
    op.drop_index("ix_indexing_jobs_note_id", table_name="indexing_jobs")
    op.drop_table("indexing_jobs")

    op.drop_column("ai_generations", "latency_ms")
    op.drop_column("ai_generations", "model_name")
    op.drop_column("ai_generations", "prompt_version")
    op.drop_column("ai_generations", "completion_tokens")
    op.drop_column("ai_generations", "prompt_tokens")

    op.drop_index("ix_note_embeddings_user_model", table_name="note_embeddings")
    op.drop_constraint("uq_note_embeddings_note_chunk", "note_embeddings", type_="unique")
    op.drop_column("note_embeddings", "note_version")
    op.drop_column("note_embeddings", "embedding_dim")
    op.drop_column("note_embeddings", "embedding_model")
    op.drop_column("note_embeddings", "heading_path")
