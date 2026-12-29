FROM python:3.12-slim

# Instalar uv desde la imagen oficial
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

# Usuario no-root con permisos sobre /app
RUN useradd -m -u 1000 appuser && mkdir -p /app && chown appuser:appuser /app

WORKDIR /app

# Copiar metadatos e instalar dependencias primero para aprovechar la caché de capas
COPY --chown=appuser:appuser pyproject.toml uv.lock README.md LICENSE ./
COPY --chown=appuser:appuser src/ ./src/
COPY --chown=appuser:appuser docs/ ./docs/

USER appuser

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    MCP_TRANSPORT=streamable-http \
    MCP_HOST=0.0.0.0 \
    PORT=7860

RUN uv sync --frozen --no-dev

EXPOSE 7860

CMD ["sh", "-c", "/app/.venv/bin/mcp-boe --transport streamable-http --host ${MCP_HOST:-0.0.0.0} --port ${PORT:-7860}"]
