"""Feature toggles: the three tables behind mifal's ``/__mifal/`` contract.

Additive only. Downgrade drops the tables, and with them every toggle, its
history and the testers list.

Revision ID: 0035_feature_toggles
Revises: 0034_sratim_timeout
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from eifo_core.types import UtcDateTime

revision: str = "0035_feature_toggles"
down_revision: str | None = "0034_sratim_timeout"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "feature_toggles",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("state", sa.String(length=16), server_default="off", nullable=False),
        sa.Column("ticket", sa.Integer(), nullable=True),
        sa.Column("pr", sa.Integer(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("changed_at", UtcDateTime(), nullable=False),
        sa.Column("changed_by", sa.String(length=100), server_default="", nullable=False),
        sa.CheckConstraint("state IN ('off', 'testers', 'on')", name="ck_feature_toggles_state"),
        sa.PrimaryKeyConstraint("name"),
    )
    op.create_table(
        "feature_toggle_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("at", UtcDateTime(), nullable=False),
        sa.Column("by", sa.String(length=100), server_default="", nullable=False),
        sa.Column("from_state", sa.String(length=16), nullable=True),
        sa.Column("to_state", sa.String(length=16), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.ForeignKeyConstraint(["name"], ["feature_toggles.name"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_feature_toggle_history_name"), "feature_toggle_history", ["name"], unique=False
    )
    op.create_table(
        "feature_testers",
        sa.Column("ip", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=200), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("ip"),
    )


def downgrade() -> None:
    op.drop_table("feature_testers")
    op.drop_index(op.f("ix_feature_toggle_history_name"), table_name="feature_toggle_history")
    op.drop_table("feature_toggle_history")
    op.drop_table("feature_toggles")
