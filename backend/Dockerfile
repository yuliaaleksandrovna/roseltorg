FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install dependencies first (cached layer)
COPY pyproject.toml .
RUN uv sync --no-dev

# Copy application source
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .

EXPOSE 8000

# Run migrations with retry (handles transient DNS/readiness on first boot), then start the server
CMD ["sh", "-c", "attempt=0; until uv run alembic upgrade head; do attempt=$((attempt+1)); [ $attempt -ge 30 ] && exit 1; echo 'Waiting for postgres... (attempt '$attempt')'; sleep 2; done && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000"]
