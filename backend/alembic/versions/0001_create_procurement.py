"""create procurement table

Revision ID: 0001
Revises:
Create Date: 2026-04-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "procurement",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("platform_brief", sa.Text()),
        sa.Column("publish_date", sa.DateTime()),
        sa.Column("platform_number", sa.Text()),
        sa.Column("lot_number", sa.Integer()),
        sa.Column("pn_lot", sa.Text()),
        sa.Column("procedure_name", sa.Text()),
        sa.Column("lot_subject", sa.Text()),
        sa.Column("unit_name", sa.Text()),
        sa.Column("unit_okpd_code", sa.Text()),
        sa.Column("tags", sa.Text()),
    )


def downgrade() -> None:
    op.drop_table("procurement")
