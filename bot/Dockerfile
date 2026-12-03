# WhatsApp bot (Solution Design v0.2, section 7). Runs its migrations on start.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
RUN useradd --system --uid 10002 app
USER app
ENV PATH=/app/.venv/bin:$PATH
EXPOSE 8100
# One process: the inbound worker and the outbox dispatcher run inside it.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port 8100 --no-server-header"]
