"""Keep a debug trace on a chat turn.

Additive only: one nullable JSON column on ``chat_turns``. It is written only
when an administrator has the chat debug toggle on; null means no trace.
Downgrade drops the column, so stored traces are lost (they are diagnostics only).

Revision ID: 0039_chat_turn_debug
Revises: 0038_chat_notice_seen
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039_chat_turn_debug"
down_revision: str | None = "0038_chat_notice_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("chat_turns") as batch:
        batch.add_column(sa.Column("debug", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("chat_turns") as batch:
        batch.drop_column("debug")
