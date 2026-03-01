"""Rename confidence to readability

Revision ID: 0002
Revises: 0001
Create Date: 2026-02-28

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("files", "confidence", new_column_name="readability")


def downgrade() -> None:
    op.alter_column("files", "readability", new_column_name="confidence")
