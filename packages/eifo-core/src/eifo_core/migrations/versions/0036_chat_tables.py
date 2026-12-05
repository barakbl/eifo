"""Chat storage: conversations, turns, daily usage and a member quota override.

Additive only. Downgrade drops the three tables and the column, and with them
every stored conversation, turn and usage count, and every per-member quota
override.

Revision ID: 0036_chat_tables
Revises: 0035_feature_toggles
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from eifo_core.types import UtcDateTime

revision: str = "0036_chat_tables"
down_revision: str | None = "0035_feature_toggles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("chat_quota_override", sa.Integer(), nullable=True))

    op.create_table(
        "chat_conversations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("last_turn_at", UtcDateTime(), nullable=False),
        sa.Column("title", sa.String(length=200), server_default="", nullable=False),
        sa.Column("locked", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_conversations_user_last_turn",
        "chat_conversations",
        ["user_id", "last_turn_at"],
        unique=False,
    )
    op.create_index(
        "ix_chat_conversations_last_turn", "chat_conversations", ["last_turn_at"], unique=False
    )

    op.create_table(
        "chat_turns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("message", sa.Text(), server_default="", nullable=False),
        sa.Column("reply", sa.Text(), server_default="", nullable=False),
        sa.Column("tool_calls", sa.JSON(), nullable=False),
        sa.Column("result_ids", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(length=32), server_default="", nullable=False),
        sa.Column("profile_key", sa.String(length=64), server_default="", nullable=False),
        sa.Column("ms_first_cards", sa.Integer(), nullable=True),
        sa.Column("ms_done", sa.Integer(), nullable=True),
        sa.Column("ms_queued", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cached_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_micro_usd", sa.Integer(), server_default="0", nullable=False),
        sa.Column("feedback", sa.String(length=16), nullable=True),
        sa.ForeignKeyConstraint(["conversation_id"], ["chat_conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_turns_conversation", "chat_turns", ["conversation_id"], unique=False)
    op.create_index("ix_chat_turns_user", "chat_turns", ["user_id"], unique=False)

    op.create_table(
        "chat_usage_days",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("turns", sa.Integer(), server_default="0", nullable=False),
        sa.Column("declines", sa.Integer(), server_default="0", nullable=False),
        sa.Column("cost_micro_usd", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "day"),
    )


def downgrade() -> None:
    op.drop_table("chat_usage_days")
    op.drop_index("ix_chat_turns_user", table_name="chat_turns")
    op.drop_index("ix_chat_turns_conversation", table_name="chat_turns")
    op.drop_table("chat_turns")
    op.drop_index("ix_chat_conversations_last_turn", table_name="chat_conversations")
    op.drop_index("ix_chat_conversations_user_last_turn", table_name="chat_conversations")
    op.drop_table("chat_conversations")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("chat_quota_override")
