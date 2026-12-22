# syntax=docker/dockerfile:1

# --- web app: web/dist ------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- API, MCP server and the built web app ---------------------------------------------
FROM python:3.13-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1
WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY twiggy ./twiggy
COPY twiggy_genie_v1_Dataset ./twiggy_genie_v1_Dataset
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist ./web/dist

COPY --chmod=755 docker-entrypoint.sh ./

RUN useradd --system --uid 10001 --home-dir /app twiggy
USER twiggy

# The host's proxy terminates TLS and sets X-Forwarded-*; one trusted hop. Set
# FORWARDED_ALLOW_IPS to the proxy's addresses so uvicorn honours those headers (the
# entrypoint refuses a wildcard). Secrets (DATABASE_URL, INTERNAL_TOKEN_SECRET, model
# keys) and APP_URL come from the host's environment.
ENV PATH="/app/.venv/bin:$PATH" \
    ENV=production \
    TRUSTED_PROXY_HOPS=1 \
    COOKIE_SECURE=true \
    WEB_DIST_DIR=/app/web/dist \
    PORT=8000
EXPOSE 8000
# Migrates (alembic upgrade head, idempotent), then execs uvicorn on $PORT.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
