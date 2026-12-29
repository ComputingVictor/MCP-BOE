"""
Tests unitarios del servidor MCP (BOEMCPServer, BOEMCPConfig, ToolAnnotations,
dispatch de herramientas, recursos dinámicos y prompts).
"""

from unittest.mock import AsyncMock

import pytest

from mcp_boe.server import BOEMCPConfig, BOEMCPServer, BOEMCPServerWithConfig
from mcp_boe.tools.analysis import AnalysisTools
from mcp_boe.tools.auxiliary import AuxiliaryTools
from mcp_boe.tools.documents import DocumentTools
from mcp_boe.tools.legislation import LegislationTools
from mcp_boe.tools.summaries import SummaryTools


@pytest.fixture
def configured_server(mock_http_client):
    """Servidor MCP con todas las herramientas inyectadas sobre mock_http_client."""
    server = BOEMCPServer()
    server.http_client = mock_http_client
    server.legislation_tools = LegislationTools(mock_http_client)
    server.summary_tools = SummaryTools(mock_http_client)
    server.auxiliary_tools = AuxiliaryTools(mock_http_client)
    server.analysis_tools = AnalysisTools(mock_http_client)
    server.document_tools = DocumentTools(mock_http_client)
    return server


def test_all_32_tools_have_read_only_annotations(configured_server):
    all_tools = (
        configured_server.legislation_tools.get_tools()
        + configured_server.summary_tools.get_tools()
        + configured_server.auxiliary_tools.get_tools()
        + configured_server.analysis_tools.get_tools()
        + configured_server.document_tools.get_tools()
    )
    assert len(all_tools) == 32

    names = [t.name for t in all_tools]
    assert len(names) == len(set(names)), "Hay nombres de herramientas duplicados"
    assert "read_boe_document" in names

    for tool in all_tools:
        assert tool.annotations is not None, f"Faltan annotations en {tool.name}"
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.destructiveHint is False
        assert tool.annotations.idempotentHint is True
        assert tool.annotations.openWorldHint is True


def test_help_resource_mentions_all_32_tools(configured_server):
    help_text = configured_server._get_help_content()
    all_tools = (
        configured_server.legislation_tools.get_tools()
        + configured_server.summary_tools.get_tools()
        + configured_server.auxiliary_tools.get_tools()
        + configured_server.analysis_tools.get_tools()
        + configured_server.document_tools.get_tools()
    )
    for tool in all_tools:
        assert tool.name in help_text, f"{tool.name} falta en boe://help"


@pytest.mark.asyncio
async def test_dynamic_resources_resolve_properly(configured_server):
    law = await configured_server._read_resource_content("boe://law/BOE-A-2015-10566")
    assert "BOE-A-2015-10566" in law

    summary = await configured_server._read_resource_content("boe://summary/20240529")
    assert "29 de mayo de 2024" in summary

    depts = await configured_server._read_resource_content("boe://tables/departamentos")
    assert "Jefatura del Estado" in depts

    help_content = await configured_server._read_resource_content("boe://help")
    assert "Guía del MCP BOE" in help_content

    configured_server.http_client.health_check = AsyncMock(return_value=True)
    status = await configured_server._read_resource_content("boe://status")
    assert "operativo" in status.lower()


@pytest.mark.asyncio
async def test_dynamic_resource_block_and_invalid_uris(configured_server):
    configured_server.http_client.get_law_by_id = AsyncMock(
        return_value={
            "data": {
                "bloque": {
                    "id": "a1",
                    "tipo": "precepto",
                    "titulo": "Artículo 1",
                    "version": [
                        {
                            "id_norma": "BOE-A-2015-10566",
                            "fecha_publicacion": "20151002",
                            "fecha_vigencia": "20151103",
                            "contenido_html": "<p>Texto del artículo 1.</p>",
                        }
                    ],
                }
            }
        }
    )
    block = await configured_server._read_resource_content("boe://law/BOE-A-2015-10566/block/a1")
    assert "Texto del artículo 1." in block

    with pytest.raises(ValueError, match="Tabla auxiliar desconocida"):
        await configured_server._read_resource_content("boe://tables/inexistente")

    with pytest.raises(ValueError, match="Recurso desconocido"):
        await configured_server._read_resource_content("boe://desconocido")


@pytest.mark.asyncio
async def test_config_wires_cache_and_rate_limit_to_http_client(monkeypatch):
    monkeypatch.setenv("BOE_HTTP_TIMEOUT", "45")
    monkeypatch.setenv("BOE_MAX_RETRIES", "5")
    monkeypatch.setenv("BOE_RETRY_DELAY", "0.5")
    monkeypatch.setenv("ENABLE_CACHE", "false")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "30")
    monkeypatch.setenv("RATE_LIMIT_WINDOW", "120")

    config = BOEMCPConfig()
    assert config.http_timeout == 45.0
    assert config.max_retries == 5
    assert config.retry_delay == 0.5
    assert config.enable_cache is False
    assert config.rate_limit_requests == 30
    assert config.rate_limit_window == 120.0

    server = BOEMCPServerWithConfig(config)
    await server.initialize()
    try:
        assert server.http_client.enable_cache is False
        assert server.http_client._rate_limiter is not None
        assert server.http_client._rate_limiter.max_requests == 30
        assert server.http_client._rate_limiter.window_seconds == 120.0
        assert server.document_tools.http_client is server.http_client
    finally:
        await server.cleanup()
