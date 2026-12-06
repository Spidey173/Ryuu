"""Add generated tsvector search_vector column and GIN index on note_embeddings

Revision ID: 0005_fts_tsvector_gin
Revises: 0004_lease_fencing
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op

revision: str = "0005_fts_tsvector_gin"
down_revision: Union[str, None] = "0004_lease_fencing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE note_embeddings
        ADD COLUMN search_vector tsvector
        GENERATED ALWAYS AS (
            setweight(to_tsvector('english', coalesce(heading_path, '')), 'A') ||
            setweight(to_tsvector('english', coalesce(chunk_text, '')), 'B')
        ) STORED
        """
    )
    op.execute("CREATE INDEX ix_note_embeddings_search_vector_gin ON note_embeddings USING gin (search_vector)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_note_embeddings_search_vector_gin")
    op.execute("ALTER TABLE note_embeddings DROP COLUMN IF EXISTS search_vector")
