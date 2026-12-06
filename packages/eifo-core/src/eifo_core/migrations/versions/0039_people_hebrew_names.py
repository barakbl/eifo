"""Hebrew names for people: other spellings, a folded search column, a check stamp.

``people.name_he`` is filled for under one person in a hundred, so a Hebrew
search for a person almost never matched. This adds the columns the fix needs:

- ``aliases_he``: other Hebrew spellings, joined with ``" | "``.
- ``search_he``: the folded Hebrew name and aliases (final letter forms
  unified), which is what the people index searches in Hebrew.
- ``names_checked_at``: when TMDB was asked, so the backfill is resumable.

The people index is recreated over ``(name_en, name_he, aliases_he, search_he)``
and rebuilt. Nothing is dropped from ``people``; the downgrade drops the three
new columns (the spellings and the stamps are lost, ``name_he`` is kept) and
restores the two-column index.

Revision ID: 0039_people_hebrew_names
Revises: 0038_chat_notice_seen
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from eifo_core.fts import PEOPLE, SearchIndex
from eifo_core.hebrew import search_text
from eifo_core.types import UtcDateTime

revision: str = "0039_people_hebrew_names"
down_revision: str | None = "0038_chat_notice_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The index as it was before this migration (0014), for the downgrade.
PREVIOUS = SearchIndex(name="people_fts", source="people", columns=("name_en", "name_he"))


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _create_index(index: SearchIndex) -> None:
    op.execute(
        f"""
        CREATE VIRTUAL TABLE {index.name} USING fts5(
            {", ".join(index.columns)},
            content='{index.source}',
            content_rowid='id',
            tokenize="unicode61 remove_diacritics 2",
            prefix='2 3'
        )
        """
    )
    for statement in index.triggers.values():
        op.execute(statement)
    op.execute(index.rebuild)


def _drop_index(index: SearchIndex) -> None:
    for name in reversed(list(index.triggers)):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.execute(f"DROP TABLE IF EXISTS {index.name}")


def upgrade() -> None:
    # The old triggers name columns the batch rebuild below does not touch, but
    # they go first so that the backfill of search_he is not written to an
    # index shaped for something else.
    if _is_sqlite():
        _drop_index(PREVIOUS)

    with op.batch_alter_table("people") as batch:
        batch.add_column(sa.Column("aliases_he", sa.Text(), nullable=True))
        batch.add_column(sa.Column("search_he", sa.Text(), nullable=True))
        batch.add_column(sa.Column("names_checked_at", UtcDateTime(), nullable=True))

    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, name_he FROM people WHERE name_he IS NOT NULL")).all()
    for person_id, name_he in rows:
        bind.execute(
            sa.text("UPDATE people SET search_he = :folded WHERE id = :id"),
            {"folded": search_text(name_he, None), "id": person_id},
        )

    if _is_sqlite():
        _create_index(PEOPLE)


def downgrade() -> None:
    if _is_sqlite():
        _drop_index(PEOPLE)

    with op.batch_alter_table("people") as batch:
        batch.drop_column("names_checked_at")
        batch.drop_column("search_he")
        batch.drop_column("aliases_he")

    if _is_sqlite():
        _create_index(PREVIOUS)
