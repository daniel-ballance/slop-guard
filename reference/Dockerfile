# syntax=docker/dockerfile:1
# Pin base images by immutable SHA-256 digest in CI/production builds (updated by Renovate/Dependabot).

FROM python:3.15-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.17 /uv /uvx /bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev

COPY src ./src
RUN uv sync --locked --no-editable --no-dev

FROM python:3.15-slim AS runtime

RUN groupadd --system app && useradd --system --gid app app

WORKDIR /app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --chown=app:app alembic.ini ./alembic.ini
COPY --chown=app:app migrations ./migrations

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    REFSVC_DATABASE_URL="sqlite+aiosqlite:///./refsvc_dev.db"

USER app

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn refsvc.bootstrap.app:create_default_app --factory --host 0.0.0.0 --port 8000"]
