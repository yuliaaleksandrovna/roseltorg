"""add full-text search index on procurement

Revision ID: 0002
Revises: 0001
Create Date: 2026-04-11
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX IF NOT EXISTS procurement_fts_idx
        ON procurement
        USING gin(
            to_tsvector('russian',
                coalesce(lot_subject, '')       || ' ' ||
                coalesce(procedure_name, '')    || ' ' ||
                coalesce(unit_name, '')         || ' ' ||
                coalesce(tags, '')
            )
        )
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS procurement_fts_idx")
