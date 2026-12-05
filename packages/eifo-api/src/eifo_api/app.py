"""Application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI

from eifo_api import __version__
from eifo_api.caching import CatalogCacheMiddleware
from eifo_api.chat.profiles import profile_for, startup_check
from eifo_api.chat.runtime import get_runtime
from eifo_api.chat.store import purge_expired
from eifo_api.deps import require_membership
from eifo_api.errors import install_error_handlers
from eifo_api.logging_privacy import install_log_filters
from eifo_api.metrics.traffic import TrafficMiddleware
from eifo_api.oauth import configured_providers, redirect_uri
from eifo_api.ratelimit import Buckets, RateLimitMiddleware
from eifo_api.remote_mcp import mount_remote_mcp
from eifo_api.routers import (
    additions,
    admin,
    admin_chat,
    auth,
    catalog,
    chat,
    connect,
    enriching,
    ingest,
    me,
    meta,
    monitoring,
    reviews,
    stats,
    syncing,
)
from eifo_api.static import mount_client, mount_images
from eifo_api.tmdb import TmdbLookup
from eifo_api.toggles import ToggleConfig, features_router
from eifo_api.toggles import router as toggles_router
from eifo_core.db import create_engine_from_settings, make_session_factory, require_schema
from eifo_core.fts import ensure_search_triggers, missing_triggers
from eifo_core.match import FoldedTitles
from eifo_core.migrate import ensure_current
from eifo_core.settings import Settings, get_settings

API_PREFIX = "/api/v1"

logger = logging.getLogger("eifo.api")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ready the database before serving, and dispose it after.

    With ``auto_migrate`` on (the default) the schema is brought to head here,
    so deploying a version that adds a migration is a restart and nothing else,
    and search triggers lost to a table rebuild are put back. With it off, an
    absent schema fails here with an actionable message rather than 500ing on
    the first request, and a search index nothing is updating is reported rather
    than quietly repaired - this process was told not to touch the schema.
    """
    engine = app.state.engine
    settings = app.state.settings
    warm: asyncio.Task[None] | None = None
    try:
        # Inside the try: a failed readiness check must still release the pool.
        if settings.auto_migrate:
            applied = ensure_current(engine, settings.db_url)
            if applied is not None:
                logger.info("database migrated to %s", applied)
            ensure_search_triggers(engine)
        else:
            require_schema(engine, settings.db_url)
            with engine.connect() as connection:
                if missing_triggers(connection):
                    logger.warning(
                        "search index is not being updated: its triggers are missing. "
                        "Run `eifo-fetch db upgrade` to restore them."
                    )
        logger.info("eifo-api %s ready", __version__)
        _purge_old_chats(app)
        warm = _start_chat_warm_up(app)
        _say_where_sign_in_goes(settings)
        if settings.serve_workers > 1:
            logger.error(
                "serve_workers=%d: chat queues turns in one process, so it is switched off",
                settings.serve_workers,
            )
        # The connector's sessions live as long as the app does.
        sessions = app.state.mcp_sessions
        if sessions is not None:
            async with sessions.run():
                yield
        else:
            yield
    finally:
        if warm is not None:
            warm.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await warm
        engine.dispose()
        if app.state.tmdb is not None:
            app.state.tmdb.close()


def _start_chat_warm_up(app: FastAPI) -> asyncio.Task[None] | None:
    """Start priming the local model with the fixed prefix, without delaying startup.

    The task retries until the runtime is healthy, so no member pays the cold
    read of the prefix. Only for a profile with a ``base_url``: with none there
    is no local runtime to wait for. A failure here is logged, never fatal.
    """
    try:
        profile = profile_for(None, app.state.settings)
        if not profile.base_url:
            return None
        return asyncio.create_task(get_runtime(app).warm_up(profile), name="chat-warm-up")
    except Exception:
        logger.exception("starting the chat warm-up failed")
        return None


def _purge_old_chats(app: FastAPI) -> None:
    """Delete conversations 30 days past their last turn, once per start.

    The API has no scheduler (the fetcher's is not run on the server), so, like
    expired sessions, old rows are tidied where the process is already awake.
    A failure here is logged and never stops the app from serving.
    """
    try:
        with app.state.session_factory() as session:
            purge_expired(session)
    except Exception:
        logger.exception("purging old chat conversations failed")


def _say_where_sign_in_goes(settings: Settings) -> None:
    """Log the redirect URI sign-in will hand the provider.

    One line, at startup, because the value is derived from ``public_origin``
    and nothing else prints it - so getting it wrong produced a sign-in that
    failed several redirects away from the setting responsible, with nothing
    anywhere to compare against the provider's own list. It is not a secret; it
    is in the address bar of every sign-in.
    """
    for provider in configured_providers(settings):
        logger.info(
            "sign-in with %s returns to %s", provider.value, redirect_uri(provider, settings)
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    Args:
        settings: overrides the process-wide settings; used by the test suite.
    """
    settings = settings or get_settings()

    app = FastAPI(
        title="Eifo API",
        version=__version__,
        summary="What is streaming in Israel, and is it any good?",
        lifespan=_lifespan,
    )

    startup_check(settings)
    engine = create_engine_from_settings(settings)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    # The folded catalog the matcher compares against, kept between requests.
    # Rebuilding it is most of what a sync chunk costs, and nothing about it
    # belongs to one request; FoldedTitles checks the catalog has not moved
    # before it hands the fold over.
    app.state.folded_titles = FoldedTitles()
    # Only with a key: without one, adding a film is off and says so (503),
    # and the client is told not to offer it (``can_add_titles``).
    key = settings.tmdb_api_key
    app.state.tmdb = TmdbLookup(key.get_secret_value()) if key else None
    app.state.rate_limits = {}
    # Read once, from MIFAL_ADMIN_TOKEN, MIFAL_SMOKE_TOKEN and MIFAL_TRUSTED_PROXIES.
    app.state.toggle_config = ToggleConfig.from_env()

    install_error_handlers(app)
    install_log_filters()
    app.add_middleware(CatalogCacheMiddleware)
    # Added last, so it runs first: a request over its caller's limit is
    # turned away before anything else spends time on it.
    app.state.rate_buckets = Buckets()
    app.add_middleware(RateLimitMiddleware)
    # Outermost of all, so a request the limiter turns away is counted too.
    app.add_middleware(TrafficMiddleware)
    # The catalog surface, closed on a members-only instance. `auth` is not
    # here and must never be: a gate somebody cannot reach the sign-in through
    # is a locked building with the key inside.
    gated = [Depends(require_membership)]
    app.include_router(meta.router, prefix=API_PREFIX, dependencies=gated)
    app.include_router(catalog.router, prefix=API_PREFIX, dependencies=gated)
    app.include_router(stats.router, prefix=API_PREFIX, dependencies=gated)
    app.include_router(auth.router, prefix=API_PREFIX)
    app.include_router(me.router, prefix=API_PREFIX)
    app.include_router(chat.router, prefix=API_PREFIX)
    app.include_router(admin_chat.router, prefix=API_PREFIX)
    app.include_router(additions.router, prefix=API_PREFIX)
    app.include_router(connect.router, prefix=API_PREFIX)
    app.include_router(admin.router, prefix=API_PREFIX)
    # Not gated: `require_membership` refuses an anonymous caller, and every
    # route here already demands an administrator. Adding it would only mean a
    # members-only instance answered 401 where it otherwise answers 404, which
    # tells a stranger the surface is there.
    app.include_router(ingest.router, prefix=API_PREFIX)
    app.include_router(syncing.router, prefix=API_PREFIX)
    app.include_router(enriching.router, prefix=API_PREFIX)
    app.include_router(reviews.router, prefix=API_PREFIX, dependencies=gated)
    # Not gated either: /metrics answers only to its own token, and the gate
    # is how a browser signed in to Eifo gets into Grafana.
    app.include_router(monitoring.router, prefix=API_PREFIX)

    # mifal's toggle contract: not gated and not under the API prefix, since it
    # answers only to its own tokens (a 401 otherwise), and the features list
    # is public by design - it is what the page asks before anybody signs in.
    app.include_router(toggles_router)
    app.include_router(features_router, prefix=API_PREFIX)

    # Before the client: its catch-all would otherwise answer /mcp and the
    # OAuth endpoints with the web app.
    app.state.mcp_sessions = mount_remote_mcp(app, settings)

    mount_images(app, Path(settings.images_dir))
    # Registered last: its catch-all route must not shadow the API.
    mount_client(app, _web_dir(settings))

    return app


def _web_dir(settings: Settings) -> Path:
    """Where the static client lives.

    Counting parent directories from the module only works in a source
    checkout; once the package is installed into a virtualenv the same
    arithmetic lands inside the venv, and the client silently stops being
    served. So the location is looked for rather than derived: an explicit
    setting first, then the working directory (which is how the container is
    laid out), then the source tree.
    """
    if settings.web_dir is not None:
        return settings.web_dir

    candidates = (
        Path.cwd() / "web",
        Path(__file__).resolve().parents[4] / "web",
    )
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate

    return candidates[0]
