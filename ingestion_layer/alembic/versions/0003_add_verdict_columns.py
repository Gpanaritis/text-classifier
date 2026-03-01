"""Add verdict columns to files

Revision ID: 0003
Revises: 0002
Create Date: 2026-02-28

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("files", sa.Column("is_verdict", sa.Boolean(), nullable=True))
    op.add_column("files", sa.Column("verdict_label", sa.String(), nullable=True))
    op.add_column("files", sa.Column("verdict_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("files", "verdict_reason")
    op.drop_column("files", "verdict_label")
    op.drop_column("files", "is_verdict")
