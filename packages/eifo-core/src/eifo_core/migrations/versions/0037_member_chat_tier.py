"""A chat tier per member: which chat model each member gets.

Additive only: one nullable column, null meaning the free tier. Downgrade drops
the column, and with it every member's tier; they all fall back to the free
local model until the tiers are set again.

Revision ID: 0037_member_chat_tier
Revises: 0036_chat_tables
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_member_chat_tier"
down_revision: str | None = "0036_chat_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("members") as batch:
        batch.add_column(sa.Column("chat_tier", sa.String(length=16), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("members") as batch:
        batch.drop_column("chat_tier")
