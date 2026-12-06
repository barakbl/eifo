"""Migrations must produce exactly the schema the models describe."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from eifo_core.migrate import (
    alembic_config,
    current_revision,
    downgrade,
    ensure_current,
    head_revision,
    include_object,
    is_current,
    upgrade,
)
from eifo_core.models import Base
from eifo_core.notes import clean as clean_note

EXPECTED_TABLES = {
    "availability",
    "enrich_attempts",
    "fetch_runs",
    "genres",
    "match_reviews",
    "sessions",
    "sources",
    "title_genres",
    "titles",
    "user_items",
    "users",
}


def _migrated_engine(tmp_path: Path) -> Engine:
    db_url = f"sqlite:///{tmp_path / 'migrated.db'}"
    upgrade(db_url)
    return create_engine(db_url)


def test_upgrade_creates_every_table(tmp_path: Path) -> None:
    engine = _migrated_engine(tmp_path)
    try:
        assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    finally:
        engine.dispose()


def test_upgrade_stamps_the_head_revision(tmp_path: Path) -> None:
    """Compared against the actual head so adding a migration cannot break this."""
    head = ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()

    engine = _migrated_engine(tmp_path)
    try:
        assert current_revision(engine) == head
    finally:
        engine.dispose()


def test_unmigrated_database_has_no_revision(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'blank.db'}")
    try:
        assert current_revision(engine) is None
    finally:
        engine.dispose()


def test_migrated_schema_matches_the_models(tmp_path: Path) -> None:
    """The drift guard: a model change without a migration fails here."""
    engine = _migrated_engine(tmp_path)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={
                    "compare_type": True,
                    "render_as_batch": True,
                    # Search infrastructure is built by a migration rather than
                    # declared as a model; excluded here exactly as in env.py.
                    "include_object": include_object,
                },
            )
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()

    assert diff == [], f"models and migrations have diverged: {diff}"


class TestEnrichAttemptBackfill:
    """0009 has to take existing ratings as evidence of a past attempt.

    Without that, every already-rated title would look never attempted, and
    the first run after the upgrade would re-read the whole catalog instead of
    the titles that have genuinely never been tried.
    """

    def _seed(self, db_url: str) -> Engine:
        upgrade(db_url, "0008_fts_triggers")
        engine = create_engine(db_url)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO titles (id, type, name_en, created_at, updated_at) VALUES "
                    "(1, 'movie', 'Rated', '2026-08-01 00:00:00', '2026-08-01 00:00:00'), "
                    "(2, 'movie', 'Unrated', '2026-08-01 00:00:00', '2026-08-01 00:00:00')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO external_ratings "
                    "(title_id, provider, score_raw, score_normalized, fetched_at) VALUES "
                    "(1, 'imdb', 8.4, 84, '2026-08-10 12:00:00'), "
                    "(1, 'tmdb', 7.9, 79, '2026-08-12 12:00:00')"
                )
            )
        return engine

    def test_a_rated_title_is_dated_by_its_freshest_rating(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'backfill.db'}"
        engine = self._seed(db_url)
        try:
            upgrade(db_url)

            with engine.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT attempted_at, outcome, fruitless, due_at "
                        "FROM enrich_attempts WHERE title_id = 1"
                    )
                ).one()
            attempted_at, outcome, fruitless, due_at = row
            assert str(attempted_at).startswith("2026-08-12")
            assert outcome == "ok"
            assert fruitless == 0
            # Immediately eligible: never-attempted titles still sort ahead of it.
            assert due_at == attempted_at
        finally:
            engine.dispose()

    def test_a_title_that_was_never_rated_gets_no_row(self, tmp_path: Path) -> None:
        """It has to stay 'never attempted' - that is what puts it at the front."""
        db_url = f"sqlite:///{tmp_path / 'backfill-unrated.db'}"
        engine = self._seed(db_url)
        try:
            upgrade(db_url)

            with engine.connect() as connection:
                found = connection.execute(
                    text("SELECT count(*) FROM enrich_attempts WHERE title_id = 2")
                ).scalar()
            assert found == 0
        finally:
            engine.dispose()


class TestPlaceholderYears:
    """0 means "we do not know" and 2999 means "not scheduled"; neither is a year."""

    def _years(self, tmp_path: Path, seeded: str) -> list[int | None]:
        db_url = f"sqlite:///{tmp_path / 'years.db'}"
        upgrade(db_url, "0010_run_statuses")
        engine = create_engine(db_url)
        try:
            with engine.begin() as connection:
                connection.execute(text(seeded))
            upgrade(db_url)
            with engine.connect() as connection:
                return [
                    row[0]
                    for row in connection.execute(text("SELECT year FROM titles ORDER BY id")).all()
                ]
        finally:
            engine.dispose()

    def test_placeholders_are_cleared_and_real_years_kept(self, tmp_path: Path) -> None:
        years = self._years(
            tmp_path,
            "INSERT INTO titles (id, type, name_he, year, created_at, updated_at) VALUES "
            "(1, 'movie', 'אפס', 0, '2026-08-01 00:00:00', '2026-08-01 00:00:00'), "
            "(2, 'movie', 'עתיד', 2999, '2026-08-01 00:00:00', '2026-08-01 00:00:00'), "
            "(3, 'movie', 'אמיתי', 2015, '2026-08-01 00:00:00', '2026-08-01 00:00:00'), "
            "(4, 'movie', 'ישן', 1927, '2026-08-01 00:00:00', '2026-08-01 00:00:00'), "
            "(5, 'movie', 'ללא', NULL, '2026-08-01 00:00:00', '2026-08-01 00:00:00')",
        )

        assert years == [None, None, 2015, 1927, None]


class TestWatchLinksThatWentBackToTmdb:
    """A "Watch" button on a Netflix row that opened themoviedb.org.

    The provider harvester had no per-service link to store, so it stored
    TMDB's own watch page. ``record_offer`` only ever overwrites a link with a
    new one and never clears it, so those rows would keep the old value through
    any number of syncs - which is why this is a migration and not just a change
    to what the harvester writes.
    """

    def _links(self, tmp_path: Path, seeded: list[str]) -> list[str | None]:
        db_url = f"sqlite:///{tmp_path / 'links.db'}"
        upgrade(db_url, "0025_invited_members_and_api_tokens")
        engine = create_engine(db_url)
        try:
            with engine.begin() as connection:
                for statement in seeded:
                    connection.execute(text(statement))
            upgrade(db_url)
            with engine.connect() as connection:
                return [
                    row[0]
                    for row in connection.execute(
                        text("SELECT deep_link_url FROM availability ORDER BY id")
                    ).all()
                ]
        finally:
            engine.dispose()

    def test_a_tmdb_watch_page_goes_and_a_real_link_stays(self, tmp_path: Path) -> None:
        now = "'2026-09-08 00:00:00'"
        links = self._links(
            tmp_path,
            [
                "INSERT INTO titles (id, type, name_he, created_at, updated_at) VALUES "
                f"(1, 'series', 'חוטים', {now}, {now})",
                "INSERT INTO sources "
                "(id, key, name, kind, website_url, active, created_at, updated_at) VALUES "
                "(1, 'netflix_il', 'Netflix', 'subscription', 'https://www.netflix.com', 1, "
                f"{now}, {now})",
                "INSERT INTO availability (id, title_id, source_id, offer_type, deep_link_url, "
                "first_seen, last_seen, is_current, miss_count) VALUES "
                "(1, 1, 1, 'stream', "
                f"'https://www.themoviedb.org/tv/1438/watch?locale=IL', {now}, {now}, 1, 0), "
                "(2, 1, 1, 'rent', 'https://www.themoviedb.org/movie/9/watch', "
                f"{now}, {now}, 1, 0), "
                f"(3, 1, 1, 'buy', 'https://www.freetv.co.il/watch/12345', {now}, {now}, 1, 0), "
                f"(4, 1, 1, 'free', NULL, {now}, {now}, 1, 0)",
            ],
        )

        assert links == [None, None, "https://www.freetv.co.il/watch/12345", None]

    def test_tmdb_as_a_ratings_provider_is_left_alone(self, tmp_path: Path) -> None:
        """Its site URL is a credit, not a watch link, and lives elsewhere."""
        db_url = f"sqlite:///{tmp_path / 'providers.db'}"
        upgrade(db_url)
        engine = create_engine(db_url)
        try:
            with engine.connect() as connection:
                sites = connection.execute(
                    text("SELECT website_url FROM rating_providers WHERE provider = 'tmdb'")
                ).scalar()
        finally:
            engine.dispose()

        assert sites == "https://www.themoviedb.org"


class TestMemberAdditions:
    """0027 rebuilds ``titles``, which is what took the search triggers once."""

    NOW = "'2026-10-05 00:00:00'"

    def test_search_still_follows_writes_after_the_rebuild(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'additions.db'}"
        upgrade(db_url, "0026_watch_links_go_to_the_service")
        engine = create_engine(db_url)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO titles (id, type, name_en, created_at, updated_at) "
                        f"VALUES (1, 'movie', 'Before', {self.NOW}, {self.NOW})"
                    )
                )
            upgrade(db_url)
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO titles (id, type, name_en, created_at, updated_at) "
                        f"VALUES (2, 'movie', 'After', {self.NOW}, {self.NOW})"
                    )
                )
                found = connection.execute(
                    text(
                        "SELECT rowid FROM titles_fts WHERE titles_fts MATCH 'Before OR After' "
                        "ORDER BY rowid"
                    )
                ).all()
                kept = connection.execute(text("SELECT added_at FROM titles WHERE id = 1")).one()
        finally:
            engine.dispose()

        assert [row[0] for row in found] == [1, 2]
        assert kept == (None,)

    def test_downgrade_leaves_search_working(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'additions-down.db'}"
        upgrade(db_url)
        downgrade(db_url, "0026_watch_links_go_to_the_service")
        engine = create_engine(db_url)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO titles (id, type, name_en, created_at, updated_at) "
                        f"VALUES (1, 'movie', 'Later', {self.NOW}, {self.NOW})"
                    )
                )
                found = connection.execute(
                    text("SELECT rowid FROM titles_fts WHERE titles_fts MATCH 'Later'")
                ).all()
                columns = {column["name"] for column in inspect(connection).get_columns("titles")}
        finally:
            engine.dispose()

        assert found == [(1,)]
        assert "added_at" not in columns


class TestFormattedNotes:
    """0032 turns plain notes into HTML and gives them room to be formatted."""

    NOW = "'2026-11-01 00:00:00'"

    def _seed(self, db_url: str, notes: dict[int, str]) -> Engine:
        upgrade(db_url, "0031_poster_backups")
        engine = create_engine(db_url)
        with engine.begin() as connection:
            for row_id, note in notes.items():
                connection.execute(
                    text(
                        "INSERT INTO user_items "
                        "(id, user_id, title_id, want_to_watch, watched, note, created_at, "
                        f"updated_at) VALUES (:id, 1, :id, 0, 1, :note, {self.NOW}, {self.NOW})"
                    ),
                    {"id": row_id, "note": note},
                )
        return engine

    @staticmethod
    def _notes(engine: Engine) -> dict[int, str | None]:
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id, note FROM user_items ORDER BY id")).all()
        return {row_id: note for row_id, note in rows}

    def test_a_plain_note_keeps_its_lines_and_its_symbols(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'notes.db'}"
        engine = self._seed(db_url, {1: "Tom & Jerry\n\nI <3 it", 2: "לצפות עם אמא"})
        try:
            upgrade(db_url)
            notes = self._notes(engine)
        finally:
            engine.dispose()

        assert notes == {
            1: "<p>Tom &amp; Jerry</p><p><br></p><p>I &lt;3 it</p>",
            2: "<p>לצפות עם אמא</p>",
        }

    def test_the_converted_note_is_what_the_cleaner_would_write(self, tmp_path: Path) -> None:
        """Otherwise the first save of an untouched note would change it."""
        plain = "first line\n\n  second   line & more  \nthird <3"
        db_url = f"sqlite:///{tmp_path / 'notes-clean.db'}"
        engine = self._seed(db_url, {1: plain})
        try:
            upgrade(db_url)
            stored = self._notes(engine)[1]
        finally:
            engine.dispose()

        cleaned = clean_note(plain)
        assert cleaned is not None
        assert stored == cleaned.html
        assert clean_note(stored) == cleaned

    def test_a_long_formatted_note_now_fits_and_a_huge_one_does_not(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'notes-long.db'}"
        engine = self._seed(db_url, {})
        try:
            upgrade(db_url)
            with engine.begin() as connection:
                insert = text(
                    "INSERT INTO user_items (id, user_id, title_id, want_to_watch, watched, note, "
                    f"created_at, updated_at) VALUES (:id, 1, :id, 0, 0, :note, {self.NOW}, "
                    f"{self.NOW})"
                )
                connection.execute(insert, {"id": 1, "note": "<p>" + "א" * 10_000 + "</p>"})
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(insert, {"id": 2, "note": "א" * 50_001})
        finally:
            engine.dispose()

    def test_the_rebuilt_table_keeps_its_keys_and_indexes(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'notes-keys.db'}"
        engine = self._seed(db_url, {})
        try:
            upgrade(db_url)
            with engine.connect() as connection:
                inspector = inspect(connection)
                deletes = {
                    key["referred_table"]: key["options"].get("ondelete")
                    for key in inspector.get_foreign_keys("user_items")
                }
                indexes = {index["name"] for index in inspector.get_indexes("user_items")}
        finally:
            engine.dispose()

        assert deletes == {"users": "CASCADE", "titles": "CASCADE"}
        assert {"ix_user_items_user_watched", "ix_user_items_user_want"} <= indexes

    def test_downgrade_brings_back_plain_text_within_the_old_limit(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'notes-down.db'}"
        engine = self._seed(db_url, {})
        try:
            upgrade(db_url)
            with engine.begin() as connection:
                for row_id, note in {
                    1: "<h2>Why</h2><p><b>Tom</b> &amp; Jerry<br>again</p><p><br></p><p>end</p>",
                    2: "<p>" + "a" * 3000 + "</p>",
                    3: "<p><br></p>",
                }.items():
                    connection.execute(
                        text(
                            "INSERT INTO user_items (id, user_id, title_id, want_to_watch, "
                            "watched, note, created_at, updated_at) VALUES "
                            f"(:id, 1, :id, 0, 1, :note, {self.NOW}, {self.NOW})"
                        ),
                        {"id": row_id, "note": note},
                    )
            downgrade(db_url, "0031_poster_backups")
            notes = self._notes(engine)
        finally:
            engine.dispose()

        assert notes == {1: "Why\nTom & Jerry\nagain\n\nend", 2: "a" * 2000, 3: None}


def test_downgrade_removes_the_schema(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'reversible.db'}"
    upgrade(db_url)

    downgrade(db_url, "base")

    engine = create_engine(db_url)
    try:
        remaining = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    assert remaining & EXPECTED_TABLES == set()


def test_migrating_creates_a_missing_database_directory(tmp_path: Path) -> None:
    """A fresh install has no data/ yet, and SQLite will not create one.

    Migrations build their own engine rather than going through
    create_engine_from_settings, so they must ensure the directory themselves -
    otherwise the very first documented command fails with nothing more helpful
    than "unable to open database file".
    """
    nested = tmp_path / "data" / "nested"
    assert not nested.exists()

    upgrade(f"sqlite:///{nested / 'eifo.db'}")

    assert (nested / "eifo.db").exists()


def test_ensure_current_migrates_an_empty_database(tmp_path: Path) -> None:
    """A first start is just the widest possible upgrade."""
    db_url = f"sqlite:///{tmp_path / 'fresh.db'}"
    engine = create_engine(db_url)
    try:
        assert is_current(engine) is False

        applied = ensure_current(engine, db_url)

        assert applied == head_revision()
        assert is_current(engine) is True
        assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    finally:
        engine.dispose()


def test_ensure_current_catches_a_database_left_behind(tmp_path: Path) -> None:
    """The case that matters: a deploy adds a migration to a live database."""
    db_url = f"sqlite:///{tmp_path / 'behind.db'}"
    upgrade(db_url)
    engine = create_engine(db_url)
    try:
        one_back = (
            ScriptDirectory.from_config(alembic_config(db_url)).get_revision("head").down_revision
        )
        assert one_back is not None
        downgrade(db_url, one_back)
        assert is_current(engine) is False

        assert ensure_current(engine, db_url) == head_revision()
        assert is_current(engine) is True
    finally:
        engine.dispose()


def test_ensure_current_does_nothing_when_already_at_head(tmp_path: Path) -> None:
    """Every restart calls this; a no-op must stay a no-op."""
    engine = _migrated_engine(tmp_path)
    try:
        assert ensure_current(engine, str(engine.url)) is None
    finally:
        engine.dispose()


def test_a_concurrent_migration_is_not_a_failure(tmp_path: Path, monkeypatch) -> None:
    """Two services starting together: the loser finds the work already done."""
    db_url = f"sqlite:///{tmp_path / 'race.db'}"
    engine = create_engine(db_url)
    try:

        def upgrade_as_if_another_process_won(url: str, revision: str = "head") -> None:
            upgrade(url, revision)  # the winner's work
            raise RuntimeError("database is locked")

        monkeypatch.setattr("eifo_core.migrate.upgrade", upgrade_as_if_another_process_won)

        assert ensure_current(engine, db_url) == head_revision()
    finally:
        engine.dispose()


def test_a_migration_that_really_fails_still_raises(tmp_path: Path, monkeypatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'broken.db'}"
    engine = create_engine(db_url)
    try:

        def explode(url: str, revision: str = "head") -> None:
            raise RuntimeError("no such column")

        monkeypatch.setattr("eifo_core.migrate.upgrade", explode)

        with pytest.raises(RuntimeError, match="no such column"):
            ensure_current(engine, db_url)
    finally:
        engine.dispose()


TOGGLE_TABLES = frozenset({"feature_toggles", "feature_toggle_history", "feature_testers"})


class TestFeatureToggles:
    """0035 adds the three tables behind mifal's toggle contract."""

    def _tables(self, db_url: str) -> set[str]:
        engine = create_engine(db_url)
        try:
            return set(inspect(engine).get_table_names())
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'toggles.db'}"
        upgrade(db_url)
        assert self._tables(db_url) >= TOGGLE_TABLES

        downgrade(db_url, "0034_sratim_timeout")
        assert not TOGGLE_TABLES & self._tables(db_url)

        upgrade(db_url)
        assert self._tables(db_url) >= TOGGLE_TABLES

    def test_the_state_column_refuses_an_unknown_state(self, tmp_path: Path) -> None:
        engine = _migrated_engine(tmp_path)
        try:
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO feature_toggles (name, state, created_at, changed_at) "
                        "VALUES ('x', 'maybe', '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
                    )
                )
        finally:
            engine.dispose()


CHAT_TABLES = frozenset({"chat_conversations", "chat_turns", "chat_usage_days"})


class TestChatTables:
    """0036 adds the chat tables and the member quota override column."""

    def _inspect(self, db_url: str) -> tuple[set[str], set[str]]:
        engine = create_engine(db_url)
        try:
            inspector = inspect(engine)
            columns = {c["name"] for c in inspector.get_columns("users")}
            return set(inspector.get_table_names()), columns
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'chat.db'}"
        upgrade(db_url)
        tables, columns = self._inspect(db_url)
        assert tables >= CHAT_TABLES
        assert "chat_quota_override" in columns

        downgrade(db_url, "0035_feature_toggles")
        tables, columns = self._inspect(db_url)
        assert not CHAT_TABLES & tables
        assert "chat_quota_override" not in columns

        upgrade(db_url)
        tables, columns = self._inspect(db_url)
        assert tables >= CHAT_TABLES
        assert "chat_quota_override" in columns

    def test_deleting_a_user_deletes_their_chat_rows(self, tmp_path: Path) -> None:
        engine = _migrated_engine(tmp_path)
        try:
            with engine.begin() as connection:
                connection.execute(text("PRAGMA foreign_keys=ON"))
                connection.execute(
                    text(
                        "INSERT INTO users (id, auth_provider, auth_subject, display_name, "
                        "is_public, my_source_ids, created_at, last_login_at) "
                        "VALUES (1, 'google', 'g1', 'A', 0, '[]', "
                        "'2026-12-01 00:00:00', '2026-12-01 00:00:00')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO chat_conversations (id, user_id, created_at, last_turn_at) "
                        "VALUES (1, 1, '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO chat_turns (id, conversation_id, user_id, created_at, "
                        "tool_calls, result_ids) "
                        "VALUES (1, 1, 1, '2026-12-01 00:00:00', '[]', '[]')"
                    )
                )
                connection.execute(
                    text("INSERT INTO chat_usage_days (user_id, day) VALUES (1, '2026-12-01')")
                )
                connection.execute(text("DELETE FROM users WHERE id = 1"))
                for table in sorted(CHAT_TABLES):
                    count = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar()
                    assert count == 0, table
        finally:
            engine.dispose()


class TestMemberChatTier:
    """0037 adds a nullable chat tier to members."""

    def _columns(self, db_url: str) -> dict[str, bool]:
        engine = create_engine(db_url)
        try:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("members")}
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'tier.db'}"
        upgrade(db_url)
        assert self._columns(db_url)["chat_tier"] is True

        downgrade(db_url, "0036_chat_tables")
        assert "chat_tier" not in self._columns(db_url)

        upgrade(db_url)
        assert self._columns(db_url)["chat_tier"] is True


class TestChatNoticeSeen:
    """0038 adds a nullable chat notice key to users."""

    def _columns(self, db_url: str) -> dict[str, bool]:
        engine = create_engine(db_url)
        try:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("users")}
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'notice.db'}"
        upgrade(db_url)
        assert self._columns(db_url)["chat_notice_key"] is True

        downgrade(db_url, "0037_member_chat_tier")
        assert "chat_notice_key" not in self._columns(db_url)

        upgrade(db_url)
        assert self._columns(db_url)["chat_notice_key"] is True


class TestChatTurnDebug:
    """0039 adds a nullable debug trace to chat turns."""

    def _columns(self, db_url: str) -> dict[str, bool]:
        engine = create_engine(db_url)
        try:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("chat_turns")}
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'debug.db'}"
        upgrade(db_url)
        assert self._columns(db_url)["debug"] is True

        downgrade(db_url, "0038_chat_notice_seen")
        assert "debug" not in self._columns(db_url)

        upgrade(db_url)
        assert self._columns(db_url)["debug"] is True


class TestPeopleHebrewNames:
    """0039 adds Hebrew spellings to people and recreates the people index."""

    def _columns(self, db_url: str) -> dict[str, bool]:
        engine = create_engine(db_url)
        try:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("people")}
        finally:
            engine.dispose()

    def _index_columns(self, db_url: str) -> list[str]:
        engine = create_engine(db_url)
        try:
            with engine.connect() as connection:
                rows = connection.execute(text("PRAGMA table_info(people_fts)")).all()
            return [row[1] for row in rows]
        finally:
            engine.dispose()

    def test_round_trip(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'names.db'}"
        upgrade(db_url)
        columns = self._columns(db_url)
        assert all(columns[name] for name in ("aliases_he", "search_he", "names_checked_at"))
        assert self._index_columns(db_url) == ["name_en", "name_he", "aliases_he", "search_he"]

        downgrade(db_url, "0038_chat_notice_seen")
        columns = self._columns(db_url)
        assert not {"aliases_he", "search_he", "names_checked_at"} & columns.keys()
        assert self._index_columns(db_url) == ["name_en", "name_he"]

        upgrade(db_url)
        assert self._index_columns(db_url) == ["name_en", "name_he", "aliases_he", "search_he"]

    def test_existing_hebrew_names_are_folded_and_indexed(self, tmp_path: Path) -> None:
        db_url = f"sqlite:///{tmp_path / 'names2.db'}"
        upgrade(db_url, "0038_chat_notice_seen")
        engine = create_engine(db_url)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO people (id, name_he, created_at, updated_at) "
                        "VALUES (1, 'פרנקלין', '2026-12-01', '2026-12-01')"
                    )
                )
        finally:
            engine.dispose()

        upgrade(db_url)
        engine = create_engine(db_url)
        try:
            with engine.connect() as connection:
                folded = connection.execute(text("SELECT search_he FROM people")).scalar()
                found = connection.execute(
                    text("SELECT rowid FROM people_fts WHERE people_fts MATCH '\"פרנקלינ\"'")
                ).all()
        finally:
            engine.dispose()
        assert folded == "פרנקלינ"
        assert [row[0] for row in found] == [1]
