"""
Tests unitarios para DocumentTools: lectura XML estructurada (read_boe_document),
fallback automático a PDF, paginación de PDFs (start_page/max_pages) y SSRF.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.types import TextContent

from mcp_boe.tools.documents import DocumentTools


SAMPLE_BOE_DOC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<documento fecha_actualizacion="20250401">
  <metadatos>
    <identificador>BOE-A-2025-6192</identificador>
    <titulo>Resolución de 25 de marzo de 2025 sobre ayudas públicas.</titulo>
    <departamento>Ministerio de Hacienda</departamento>
    <rango>Resolución</rango>
    <fecha_publicacion>20250328</fecha_publicacion>
  </metadatos>
  <texto>
    <p class="parrafo">Primero.&#160;Se convocan las ayudas &#xAB;2025&#xBB; &amp; becas.</p>
    <table>
      <tr><th>Concepto</th><th>Cuantía</th></tr>
      <tr><td>Beca A</td><td>1.500 €</td></tr>
    </table>
  </texto>
</documento>
"""


# ---------------------------------------------------------------------------
# read_boe_document (XML-first + fallback a PDF)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_read_boe_document_parses_xml_with_metadata_and_table():
    tools = DocumentTools()
    tools._download_xml = AsyncMock(return_value=SAMPLE_BOE_DOC_XML)
    tools.read_boe_pdf = AsyncMock(side_effect=AssertionError("No debe caer a PDF si el XML es válido"))

    res = await tools.read_boe_document({"source": "BOE-A-2025-6192"})
    assert len(res) == 1
    assert isinstance(res[0], TextContent)
    text = res[0].text
    assert "BOE-A-2025-6192" in text
    assert "Ministerio de Hacienda" in text
    assert "28/03/2025" in text
    assert "Primero. Se convocan las ayudas «2025» & becas." in text
    assert "| Concepto | Cuantía |" in text
    assert "| Beca A | 1.500 € |" in text


@pytest.mark.asyncio
async def test_read_boe_document_falls_back_to_pdf_on_xml_error():
    tools = DocumentTools()
    tools._download_xml = AsyncMock(side_effect=RuntimeError("404 XML"))
    tools.read_boe_pdf = AsyncMock(return_value=[TextContent(type="text", text="CONTENIDO PDF")])

    res = await tools.read_boe_document({"source": "BOE-A-2025-6192"})
    assert res[0].text == "CONTENIDO PDF"
    tools.read_boe_pdf.assert_awaited_once()


@pytest.mark.asyncio
async def test_read_boe_document_respects_prefer_xml_false():
    tools = DocumentTools()
    tools._download_xml = AsyncMock(return_value=SAMPLE_BOE_DOC_XML)
    tools.read_boe_pdf = AsyncMock(return_value=[TextContent(type="text", text="SOLO PDF")])

    res = await tools.read_boe_document({"source": "BOE-A-2025-6192", "prefer_xml": False})
    assert res[0].text == "SOLO PDF"
    tools._download_xml.assert_not_awaited()


@pytest.mark.asyncio
async def test_read_boe_document_rejects_external_url():
    tools = DocumentTools()
    res = await tools.read_boe_document({"source": "https://evil.example/doc.xml"})
    assert "no permitida" in res[0].text.lower()


@pytest.mark.asyncio
async def test_read_boe_document_truncates_max_chars():
    long_xml = SAMPLE_BOE_DOC_XML.replace(
        "Primero.&#160;Se convocan las ayudas &#xAB;2025&#xBB; &amp; becas.",
        "Texto repetido. " * 200,
    )
    tools = DocumentTools()
    tools._download_xml = AsyncMock(return_value=long_xml)
    tools.read_boe_pdf = AsyncMock(side_effect=AssertionError("No debe caer a PDF"))

    res = await tools.read_boe_document({"source": "BOE-A-2025-6192", "max_chars": 1000})
    assert "truncado" in res[0].text.lower()


# ---------------------------------------------------------------------------
# read_boe_pdf con paginación (start_page / max_pages)
# ---------------------------------------------------------------------------

def _fake_pdf_reader_factory(pages_text):
    class FakePage:
        def __init__(self, text):
            self._text = text

        def extract_text(self):
            return self._text

    class FakeReader:
        def __init__(self, bio):
            self.pages = [FakePage(t) for t in pages_text]

    return FakeReader


@pytest.mark.asyncio
async def test_read_boe_pdf_pagination_start_page_and_continuation(monkeypatch):
    import pypdf

    pages = [f"Contenido de página {i}" for i in range(1, 6)]  # 5 páginas
    monkeypatch.setattr(pypdf, "PdfReader", _fake_pdf_reader_factory(pages))

    tools = DocumentTools()
    tools._download_pdf = AsyncMock(return_value=b"%PDF-fake")

    # Primera página (páginas 1..2)
    res1 = await tools.read_boe_pdf({
        "source": "https://www.boe.es/boe/dias/2025/03/28/pdfs/BOE-A-2025-6192.pdf",
        "start_page": 1,
        "max_pages": 2,
    })
    t1 = res1[0].text
    assert "Contenido de página 1" in t1
    assert "Contenido de página 2" in t1
    assert "Contenido de página 3" not in t1
    assert "start_page: 3" in t1

    # Segunda tanda (páginas 3..5)
    res2 = await tools.read_boe_pdf({
        "source": "https://www.boe.es/boe/dias/2025/03/28/pdfs/BOE-A-2025-6192.pdf",
        "start_page": 3,
        "max_pages": 3,
    })
    t2 = res2[0].text
    assert "3-5" in t2
    assert "Contenido de página 3" in t2
    assert "Contenido de página 5" in t2
    assert "Quedan" not in t2


@pytest.mark.asyncio
async def test_read_boe_pdf_start_page_out_of_range(monkeypatch):
    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", _fake_pdf_reader_factory(["Solo página 1"]))
    tools = DocumentTools()
    tools._download_pdf = AsyncMock(return_value=b"%PDF-fake")

    res = await tools.read_boe_pdf({
        "source": "https://www.boe.es/boe/dias/2025/03/28/pdfs/BOE-A-2025-6192.pdf",
        "start_page": 10,
    })
    assert "supera el total de páginas" in res[0].text


@pytest.mark.asyncio
async def test_read_boe_document_ignores_nested_analisis_texto_and_reads_root_texto():
    """Regresión: en xml.php del BOE existe <analisis><referencias>...<texto> antes del <texto> raíz."""
    xml_with_analisis = """<?xml version="1.0" encoding="UTF-8"?>
    <documento fecha_actualizacion="20261029114519">
      <metadatos>
        <identificador>BOE-A-2026-20742</identificador>
        <titulo>Real Decreto 806/2026, de 5 de octubre, de disolución del Congreso y del Senado.</titulo>
        <departamento>Jefatura del Estado</departamento>
        <rango>Real Decreto</rango>
        <fecha_publicacion>20261006</fecha_publicacion>
      </metadatos>
      <analisis>
        <referencias>
          <anteriores>
            <anterior><texto>el art. 42.1 de la Ley Orgánica 5/1985</texto></anterior>
          </anteriores>
        </referencias>
      </analisis>
      <texto>
        <p class="articulo">Artículo 1. Disolución de las Cortes Generales.</p>
        <p class="parrafo">Quedan disueltos el Congreso de los Diputados y el Senado.</p>
      </texto>
    </documento>
    """
    tools = DocumentTools()
    tools._download_xml = AsyncMock(return_value=xml_with_analisis)
    tools.read_boe_pdf = AsyncMock(side_effect=AssertionError("No debe caer a PDF cuando el XML tiene <texto> raíz"))

    res = await tools.read_boe_document({"source": "BOE-A-2026-20742"})
    text = res[0].text
    assert "BOE-A-2026-20742" in text
    assert "Artículo 1. Disolución de las Cortes Generales." in text
    assert "Quedan disueltos el Congreso de los Diputados y el Senado." in text
    assert "Fuente XML:" in text


@pytest.mark.asyncio
async def test_get_law_metadata_and_consolidated_law_fallback_to_diario_xml_on_404():
    """Cuando /legislacion-consolidada devuelve 404 (ej. RD 806/2026), hace fallback a Diario BOE xml.php."""
    import httpx
    from mcp_boe.models.boe_models import APIError
    from mcp_boe.tools.legislation import LegislationTools
    from mcp_boe.utils.http_client import BOEHTTPClient

    diario_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <documento fecha_actualizacion="20261029114519">
      <metadatos>
        <identificador>BOE-A-2026-20742</identificador>
        <titulo>Real Decreto 806/2026, de 5 de octubre, de disolución del Congreso y del Senado.</titulo>
        <departamento>Jefatura del Estado</departamento>
        <rango>Real Decreto</rango>
        <fecha_disposicion>20261005</fecha_disposicion>
        <numero_oficial>806/2026</numero_oficial>
        <fecha_publicacion>20261006</fecha_publicacion>
        <diario>Boletín Oficial del Estado</diario>
        <diario_numero>248</diario_numero>
        <seccion>1</seccion>
        <pagina_inicial>130564</pagina_inicial>
        <pagina_final>130567</pagina_final>
        <url_pdf>https://www.boe.es/boe/dias/2026/10/06/pdfs/BOE-A-2026-20742.pdf</url_pdf>
      </metadatos>
      <texto>
        <p class="articulo">Artículo 1. Disolución.</p>
        <p class="parrafo">Quedan disueltos el Congreso de los Diputados y el Senado.</p>
      </texto>
    </documento>
    """

    client = BOEHTTPClient(enable_cache=False)
    client.get_law_by_id = AsyncMock(side_effect=APIError(codigo=404, mensaje="Error HTTP 404"))
    client._make_request = AsyncMock(return_value=httpx.Response(200, text=diario_xml))

    tools = LegislationTools(client)

    meta = (await tools.get_law_metadata({"law_id": "BOE-A-2026-20742"}))[0].text
    assert "Real Decreto 806/2026" in meta
    assert "Documento del Diario del BOE (no consolidado)" in meta
    assert "06 de octubre de 2026" in meta
    assert "248" in meta
    assert "BOE-A-2026-20742.pdf" in meta

    full = (
        await tools.get_consolidated_law(
            {"law_id": "BOE-A-2026-20742", "include_full_text": True}
        )
    )[0].text
    assert "Artículo 1. Disolución." in full
    assert "Quedan disueltos el Congreso de los Diputados y el Senado." in full


@pytest.mark.asyncio
async def test_resolve_url_uses_injected_http_client():
    mock_client = MagicMock()
    mock_client.get_law_by_id = AsyncMock(
        return_value={"data": {"fecha_publicacion": "20151002"}}
    )
    tools = DocumentTools(http_client=mock_client)

    url = await tools._resolve_url("BOE-A-2015-10566")
    assert url == "https://www.boe.es/boe/dias/2015/10/02/pdfs/BOE-A-2015-10566.pdf"
    mock_client.get_law_by_id.assert_awaited_once_with("BOE-A-2015-10566", "metadatos")
