"""Remember which chat notice each member has seen.

Additive only: one nullable column on ``users`` holding the notice key of the
chat profile whose first-use notice the member acknowledged. Null means none
yet. Downgrade drops the column, so every member sees the notice again once.

Revision ID: 0038_chat_notice_seen
Revises: 0037_member_chat_tier
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_chat_notice_seen"
down_revision: str | None = "0037_member_chat_tier"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("chat_notice_key", sa.String(length=200), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("chat_notice_key")
