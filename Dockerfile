# One image, two entry points: the API server and the fetcher (see docker-compose.yml).
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# --extra chat adds eifo-api's OpenAI SDK for the chat assistant.
# Dependency layer: cached until the lockfile or a package manifest changes.
COPY pyproject.toml uv.lock ./
COPY packages/eifo-core/pyproject.toml packages/eifo-core/
COPY packages/eifo-api/pyproject.toml packages/eifo-api/
COPY packages/eifo-fetcher/pyproject.toml packages/eifo-fetcher/
# The remote MCP connector serves eifo-mcp's tools, so the API depends on it.
COPY packages/eifo-mcp/pyproject.toml packages/eifo-mcp/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --all-packages --extra chat --no-install-workspace --no-dev --no-editable

COPY packages/ packages/
# --no-editable copies the packages into the venv, so the runtime stage needs
# only /app/.venv and not the source tree.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --all-packages --extra chat --no-dev --no-editable


FROM python:3.12-slim-bookworm AS runtime

RUN useradd --create-home --uid 1000 eifo
WORKDIR /app

COPY --from=builder --chown=eifo:eifo /app/.venv /app/.venv
COPY --chown=eifo:eifo web/ web/
# Ops scripts, e.g. `docker compose exec api python /app/scripts/llm-check.py`.
COPY --chown=eifo:eifo scripts/ scripts/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    EIFO_TRUSTED_PROXIES="127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16" \
    EIFO_DB_URL="sqlite:///data/eifo.db" \
    EIFO_IMAGES_DIR="data/images"

# Chromium for the `kan` source, which reads a WAF-walled site through a headless
# browser (see docs.internal/03-sources.md). It goes outside $HOME so the install
# done here as root is readable by the unprivileged runtime user, which is also
# why the tree is opened up afterwards.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# The browser and its apt dependencies are most of the image, so they can be left
# out: `--build-arg INSTALL_BROWSER=0`. Only `kan` then stops working - it fails
# its own sync with a clear error and every other source proceeds.
ARG INSTALL_BROWSER=1
RUN if [ "$INSTALL_BROWSER" != "0" ]; then \
        playwright install --with-deps chromium && \
        rm -rf /var/lib/apt/lists/* && \
        chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH"; \
    fi

USER eifo
EXPOSE 3436

# Overridden by the fetcher service in docker-compose.yml.
CMD ["eifo-api", "--host", "0.0.0.0", "--port", "3436"]
