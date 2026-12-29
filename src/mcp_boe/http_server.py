"""
Servidor HTTP remoto (Streamable HTTP) para MCP-BOE.

Expone el servidor MCP sobre un único endpoint `/mcp` en modo stateless
(`json_response=True, stateless=True`), compatible con ChatGPT, Claude.ai,
Claude Code, Cursor, VS Code y cualquier cliente MCP remoto.
"""

import contextlib
import inspect
import logging
import os
from collections.abc import AsyncIterator
from typing import Any, Dict, List, Optional

import uvicorn
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

try:
    from mcp.server.transport_security import TransportSecuritySettings
except ImportError:  # mcp < 1.10 (p. ej. mcp==1.8.1 en Gradio Spaces)
    TransportSecuritySettings = None  # type: ignore[assignment,misc]
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from .server import BOEMCPConfig, BOEMCPServerWithConfig

logger = logging.getLogger(__name__)


def _parse_csv_env(name: str) -> List[str]:
    """Parsea una variable de entorno separada por comas en una lista limpia."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


class _StreamableHTTPASGIApp:
    """Adaptador ASGI que delega peticiones directamente al StreamableHTTPSessionManager.

    Al ser una instancia de clase (no función), Starlette la monta como app ASGI
    nativa dentro de `Route('/mcp', ...)` sin redirecciones 307 entre `/mcp` y `/mcp/`.
    """

    def __init__(self, session_manager: StreamableHTTPSessionManager) -> None:
        self._session_manager = session_manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._session_manager.handle_request(scope, receive, send)


def create_http_app(
    config: Optional[BOEMCPConfig] = None,
    allowed_hosts: Optional[List[str]] = None,
    allowed_origins: Optional[List[str]] = None,
) -> Starlette:
    """Crea la aplicación ASGI Starlette para servir MCP-BOE por Streamable HTTP."""
    effective_config = config or BOEMCPConfig()
    boe_server = BOEMCPServerWithConfig(effective_config)

    hosts = allowed_hosts if allowed_hosts is not None else _parse_csv_env("MCP_ALLOWED_HOSTS")
    origins = (
        allowed_origins if allowed_origins is not None else _parse_csv_env("MCP_ALLOWED_ORIGINS")
    )

    manager_kwargs: Dict[str, Any] = {
        "app": boe_server.server,
        "json_response": True,
        "stateless": True,
    }

    if (
        TransportSecuritySettings is not None
        and "security_settings" in inspect.signature(StreamableHTTPSessionManager.__init__).parameters
    ):
        if hosts or origins:
            security_settings = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=hosts,
                allowed_origins=origins,
            )
        else:
            security_settings = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        manager_kwargs["security_settings"] = security_settings

    session_manager = StreamableHTTPSessionManager(**manager_kwargs)

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        await boe_server.initialize()
        try:
            async with session_manager.run():
                logger.info("MCP BOE Streamable HTTP listo en /mcp (modo stateless)")
                yield
        finally:
            await boe_server.cleanup()

    async def root_endpoint(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "name": "mcp-boe",
                "version": "0.1.0",
                "status": "ok",
                "transport": "streamable-http",
                "mcp_endpoint": "/mcp",
                "health_endpoint": "/health",
            }
        )

    async def health_endpoint(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    mcp_asgi = _StreamableHTTPASGIApp(session_manager)

    cors_origins = origins if origins else ["*"]
    middleware = [
        Middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["*"],
            expose_headers=["Mcp-Session-Id"],
        )
    ]

    app = Starlette(
        debug=False,
        routes=[
            Route("/", endpoint=root_endpoint, methods=["GET"]),
            Route("/health", endpoint=health_endpoint, methods=["GET"]),
            Route("/mcp", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE"]),
            Route("/mcp/", endpoint=mcp_asgi, methods=["GET", "POST", "DELETE"]),
        ],
        middleware=middleware,
        lifespan=lifespan,
    )
    return app


def run_http_server(
    host: str = "0.0.0.0",
    port: int = 8000,
    config: Optional[BOEMCPConfig] = None,
) -> None:
    """Arranca el servidor MCP remoto sobre Streamable HTTP con uvicorn."""
    effective_config = config or BOEMCPConfig()
    effective_config.configure_logging()
    logger.info(
        f"Iniciando MCP BOE Streamable HTTP v0.1.0 en http://{host}:{port}/mcp "
        f"(cache={effective_config.enable_cache}, rate_limit={effective_config.rate_limit_requests})"
    )
    app = create_http_app(config=effective_config)
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level=effective_config.log_level.lower(),
    )
