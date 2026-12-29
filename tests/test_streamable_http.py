"""
Tests unitarios del transporte remoto Streamable HTTP (/mcp, /health, /)
y del parser de argumentos CLI de MCP-BOE.
"""

import httpx
import pytest

from mcp_boe.http_server import create_http_app
from mcp_boe.server import BOEMCPConfig, _build_arg_parser


MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


# ---------------------------------------------------------------------------
# Endpoints HTTP: /, /health y /mcp (Streamable HTTP stateless)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_http_root_and_health_endpoints():
    app = create_http_app(config=BOEMCPConfig())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_root = await client.get("/")
            assert r_root.status_code == 200
            data = r_root.json()
            assert data["name"] == "mcp-boe"
            assert data["transport"] == "streamable-http"
            assert data["mcp_endpoint"] == "/mcp"

            r_health = await client.get("/health")
            assert r_health.status_code == 200
            assert r_health.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_streamable_http_initialize_list_tools_call_and_resources():
    app = create_http_app(config=BOEMCPConfig())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            # 1. initialize sobre /mcp (sin redirección 307)
            init_resp = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
                    },
                },
            )
            assert init_resp.status_code == 200
            init_body = init_resp.json()
            assert init_body["result"]["serverInfo"]["name"] == "mcp-boe"

            # 2. tools/list devuelve las 32 herramientas con annotations readOnlyHint
            tools_resp = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            assert tools_resp.status_code == 200
            tools = tools_resp.json()["result"]["tools"]
            assert len(tools) == 32
            assert all(t["annotations"]["readOnlyHint"] is True for t in tools)

            # 3. tools/call ejecuta una herramienta offline (normalize_boe_reference)
            call_resp = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "normalize_boe_reference",
                        "arguments": {"reference_text": "Ley 40/2015"},
                    },
                },
            )
            assert call_resp.status_code == 200
            content_text = call_resp.json()["result"]["content"][0]["text"]
            assert "Ley 40/2015" in content_text

            # 4. resources/list incluye boe://legal-guide (probando también /mcp/)
            res_resp = await client.post(
                "/mcp/",
                headers=MCP_HEADERS,
                json={"jsonrpc": "2.0", "id": 4, "method": "resources/list", "params": {}},
            )
            assert res_resp.status_code == 200
            uris = {r["uri"] for r in res_resp.json()["result"]["resources"]}
            assert "boe://legal-guide" in uris
            assert "boe://help" in uris


@pytest.mark.asyncio
async def test_streamable_http_dns_rebinding_protection_when_allowed_hosts_set():
    app = create_http_app(
        config=BOEMCPConfig(),
        allowed_hosts=["allowed.example.com"],
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://evil.example.com") as client:
            bad = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert bad.status_code == 421

        async with httpx.AsyncClient(transport=transport, base_url="http://allowed.example.com") as client:
            ok = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert ok.status_code == 200


@pytest.mark.asyncio
async def test_streamable_http_works_without_transport_security_settings(monkeypatch):
    """Compatibilidad con mcp==1.8.x (sin TransportSecuritySettings)."""
    import mcp_boe.http_server as http_mod

    monkeypatch.setattr(http_mod, "TransportSecuritySettings", None)
    app = http_mod.create_http_app(config=BOEMCPConfig())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get("/health")
            assert resp.status_code == 200
            assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# Parser de argumentos CLI
# ---------------------------------------------------------------------------

def test_cli_arg_parser_defaults_and_env(monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "7860")

    args = _build_arg_parser().parse_args([])
    assert args.mode == "server"
    assert args.transport == "streamable-http"
    assert args.host == "127.0.0.1"
    assert args.port == 7860

    override = _build_arg_parser().parse_args(["--transport", "stdio", "--port", "9000"])
    assert override.transport == "stdio"
    assert override.port == 9000
