"""
Tests de regresión del QA en vivo contra la API real del BOE:
1. get_boe_summary cuenta documentos reales (no líneas Markdown) con max_items
2. get_borme_summary parsea sección A (`seccion[].item[]`) y filtra por provincia (2 dígitos o nombre)
3. get_boe_summary / get_borme_summary devuelven mensaje claro ante 404 (domingo/festivo)
4. search_consolidated_legislation no envía `from`/`to` redundantes junto a `range.fecha_publicacion` ni imprime «None»
5. get_law_by_id(..., 'metadata-eli') solicita `application/xml`
6. compare_law_versions y get_consolidated_law(include_full_text=True) acotan el tamaño de salida
7. normalize_boe_reference reconoce RD-ley, Real Decreto Legislativo, RDL, RD y LO
8. summarize_law_sections / explain_law_structure no generan encabezados vacíos cuando titulo == ""
"""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from mcp_boe.models.boe_models import APIError
from mcp_boe.tools.analysis import AnalysisTools
from mcp_boe.tools.legislation import LegislationTools
from mcp_boe.tools.summaries import SummaryTools
from mcp_boe.utils.http_client import BOEHTTPClient


# ---------------------------------------------------------------------------
# 1. get_boe_summary: max_items cuenta documentos, no líneas Markdown
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_boe_summary_max_items_counts_documents_not_lines():
    summary_3_docs = {
        "data": {
            "sumario": {
                "diario": [
                    {
                        "numero": "248",
                        "sumario_diario": {
                            "identificador": "BOE-S-2026-248",
                            "url_pdf": {"szKBytes": "442", "texto": "https://www.boe.es/s.pdf"},
                        },
                        "seccion": [
                            {
                                "codigo": "1",
                                "nombre": "I. Disposiciones generales",
                                "departamento": [
                                    {
                                        "codigo": "7723",
                                        "nombre": "Jefatura del Estado",
                                        "item": [
                                            {
                                                "identificador": "BOE-A-2026-1",
                                                "titulo": "Documento 1",
                                                "url_pdf": {"szKBytes": "50", "texto": "https://www.boe.es/1.pdf"},
                                            },
                                            {
                                                "identificador": "BOE-A-2026-2",
                                                "titulo": "Documento 2",
                                                "url_pdf": {"szKBytes": "60", "texto": "https://www.boe.es/2.pdf"},
                                            },
                                            {
                                                "identificador": "BOE-A-2026-3",
                                                "titulo": "Documento 3",
                                                "url_pdf": {"szKBytes": "70", "texto": "https://www.boe.es/3.pdf"},
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        }
    }
    client = MagicMock()
    client.get_boe_summary = AsyncMock(return_value=summary_3_docs)
    tools = SummaryTools(client)

    text = (await tools.get_boe_summary({"date": "20261006", "max_items": 2}))[0].text
    assert "Documento 1" in text
    assert "https://www.boe.es/1.pdf" in text
    assert "Documento 2" in text
    assert "https://www.boe.es/2.pdf" in text
    assert "Documento 3" not in text
    assert "2 de 3 documento(s)" in text


# ---------------------------------------------------------------------------
# 2. get_borme_summary: sección A con `item` directo y filtro por provincia
# ---------------------------------------------------------------------------

REAL_BORME_SHAPE = {
    "data": {
        "sumario": {
            "diario": [
                {
                    "numero": "193",
                    "sumario_diario": {
                        "identificador": "BORME-S-2026-193",
                        "url_pdf": {"szKBytes": "218", "texto": "https://www.boe.es/borme/s.pdf"},
                    },
                    "seccion": [
                        {
                            "codigo": "A",
                            "nombre": "SECCIÓN PRIMERA. Empresarios. Actos inscritos",
                            "item": [
                                {
                                    "identificador": "BORME-A-2026-193-03",
                                    "titulo": "ALICANTE/ALACANT",
                                    "url_pdf": {"szKBytes": "292", "texto": "https://www.boe.es/borme/03.pdf"},
                                    "url_html": "https://www.boe.es/diario_borme/txt.php?id=BORME-A-2026-193-03",
                                },
                                {
                                    "identificador": "BORME-A-2026-193-28",
                                    "titulo": "MADRID",
                                    "url_pdf": {"szKBytes": "980", "texto": "https://www.boe.es/borme/28.pdf"},
                                    "url_html": "https://www.boe.es/diario_borme/txt.php?id=BORME-A-2026-193-28",
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    }
}


@pytest.mark.asyncio
async def test_get_borme_summary_parses_section_a_and_filters_province():
    client = MagicMock()
    client.get_borme_summary = AsyncMock(return_value=REAL_BORME_SHAPE)
    tools = SummaryTools(client)

    all_text = (await tools.get_borme_summary({"date": "20261006"}))[0].text
    assert "ALICANTE/ALACANT" in all_text
    assert "MADRID" in all_text
    assert "BORME-A-2026-193-28" in all_text

    madrid_text = (
        await tools.get_borme_summary({"date": "20261006", "province_filter": "28"})
    )[0].text
    assert "MADRID" in madrid_text
    assert "ALICANTE" not in madrid_text


# ---------------------------------------------------------------------------
# 3. 404 en sumarios (domingo/festivo) -> mensaje claro
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_summary_404_returns_friendly_holiday_message():
    client = MagicMock()
    client.get_boe_summary = AsyncMock(side_effect=APIError(codigo=404, mensaje="Error HTTP 404"))
    client.get_borme_summary = AsyncMock(side_effect=APIError(codigo=404, mensaje="Error HTTP 404"))
    tools = SummaryTools(client)

    boe_msg = (await tools.get_boe_summary({"date": "20261004"}))[0].text
    assert "No se publicó BOE el 04/10/2026" in boe_msg
    assert "Error HTTP 404" not in boe_msg

    borme_msg = (await tools.get_borme_summary({"date": "20261004"}))[0].text
    assert "No se publicó BORME el 04/10/2026" in borme_msg


# ---------------------------------------------------------------------------
# 4. search_consolidated_legislation: fechas de publicación vs from/to
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_search_with_range_and_dates_does_not_pass_update_from_to():
    client = BOEHTTPClient(enable_cache=False)
    captured = {}

    async def fake_search(query=None, from_date=None, to_date=None, offset=0, limit=50):
        captured["query"] = query
        captured["from_date"] = from_date
        captured["to_date"] = to_date
        return {"data": []}

    client.search_legislation = AsyncMock(side_effect=fake_search)
    tools = LegislationTools(client)

    res = (
        await tools.search_consolidated_legislation(
            {"legal_range_code": "1300", "from_date": "20240101", "to_date": "20241231"}
        )
    )[0].text

    assert captured["from_date"] is None
    assert captured["to_date"] is None
    assert '"fecha_publicacion"' in captured["query"]
    assert "«None»" not in res
    assert "los filtros especificados" in res


# ---------------------------------------------------------------------------
# 5. metadata-eli solicita application/xml
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_law_by_id_metadata_eli_requests_xml():
    client = BOEHTTPClient(enable_cache=False)
    seen_headers = []

    async def fake_request(method, url, params=None, headers=None, **kwargs):
        seen_headers.append(headers or {})
        xml = '<?xml version="1.0" encoding="utf-8"?><response><status><code>200</code></status><data><eli>ok</eli></data></response>'
        return httpx.Response(200, text=xml)

    client._make_request = AsyncMock(side_effect=fake_request)
    res = await client.get_law_by_id("BOE-A-2015-10566", "metadata-eli")
    assert seen_headers[0].get("Accept") == "application/xml"
    assert res.get("data", {}).get("eli") == "ok"


# ---------------------------------------------------------------------------
# 6. Límites de tamaño en compare_law_versions y get_consolidated_law
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_compare_law_versions_caps_output_and_lists_remaining_ids():
    bloques = [
        {
            "id": f"a{i}",
            "tipo": "precepto",
            "titulo": f"Artículo {i}",
            "versiones": [
                {
                    "id_norma": "BOE-A-2025-76",
                    "fecha_publicacion": "20250103",
                    "fecha_vigencia": "20250403",
                    "contenido_html": f"<p>Nueva redacción del artículo {i}.</p>",
                },
                {
                    "id_norma": "BOE-A-2000-323",
                    "fecha_publicacion": "20000108",
                    "fecha_vigencia": "20010108",
                    "contenido_html": f"<p>Antigua redacción del artículo {i}.</p>",
                },
            ],
        }
        for i in range(1, 15)
    ]
    client = MagicMock()
    client.get_law_by_id = AsyncMock(return_value={"data": {"texto": bloques}})
    tools = LegislationTools(client)

    text = (
        await tools.compare_law_versions(
            {
                "law_id": "BOE-A-2000-323",
                "from_date": "20240101",
                "to_date": "20250501",
                "max_changes": 3,
            }
        )
    )[0].text
    assert "14 modificados" in text
    assert "Otros 11 bloque(s) con cambios" in text
    assert "`a14`" in text


# ---------------------------------------------------------------------------
# 7. normalize_boe_reference: RD-ley, Real Decreto Legislativo, RDL, RD, LO
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("RD-ley 5/2018", "Real Decreto-ley 5/2018"),
        ("RDL 11/2020", "Real Decreto-ley 11/2020"),
        ("Real Decreto Legislativo 2/2015", "Real Decreto Legislativo 2/2015"),
        ("RDLeg 2/2015", "Real Decreto Legislativo 2/2015"),
        ("RD 806/2026", "Real Decreto 806/2026"),
        ("LO 3/2018", "Ley Orgánica 3/2018"),
    ],
)
async def test_normalize_boe_reference_abbreviations_and_rdleg(mock_http_client, raw, expected):
    tools = AnalysisTools(mock_http_client)
    text = (await tools.normalize_boe_reference({"reference_text": raw}))[0].text
    assert f"`{expected}`" in text
    assert "No reconocido" not in text


# ---------------------------------------------------------------------------
# 8. Títulos vacíos en summarize_law_sections y explain_law_structure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_empty_block_title_falls_back_to_block_id():
    client = MagicMock()
    client.get_law_by_id = AsyncMock(
        side_effect=lambda law_id, sec: (
            {"data": {"texto": [{"id": "preambulo", "tipo": "preambulo", "titulo": "", "versiones": []}]}}
            if sec == "texto"
            else {"data": {"bloque": [{"id": "preambulo", "titulo": "", "fecha_actualizacion": "19781229"}]}}
        )
    )
    tools = AnalysisTools(client)

    skel = (await tools.summarize_law_sections({"law_id": "BOE-A-1978-31229"}))[0].text
    assert "## 📖 preambulo (`preambulo`)" in skel

    expl = (await tools.explain_law_structure({"law_id": "BOE-A-1978-31229"}))[0].text
    assert "- **preambulo** `preambulo`" in expl
    assert "- ****" not in expl


# ---------------------------------------------------------------------------
# 9. Ranking de relevancia jurídica en search_consolidated_legislation
# ---------------------------------------------------------------------------

def test_rank_search_results_prioritizes_foundational_state_laws():
    client = MagicMock()
    tools = LegislationTools(client)

    candidates = [
        {
            "identificador": "BOE-A-2026-999",
            "titulo": "Ley 4/2026, por la que se modifica la Constitución Española en materia X.",
            "ambito": {"codigo": "1", "texto": "Estatal"},
            "rango": {"codigo": "1300", "texto": "Ley"},
            "fecha_publicacion": "20261001",
        },
        {
            "identificador": "BOE-A-2010-888",
            "titulo": "Ley autonómica de desarrollo de la Constitución Española.",
            "ambito": {"codigo": "2", "texto": "Autonómico"},
            "rango": {"codigo": "1300", "texto": "Ley"},
            "fecha_publicacion": "20100501",
        },
        {
            "identificador": "BOE-A-1978-31229",
            "titulo": "Constitución Española.",
            "ambito": {"codigo": "1", "texto": "Estatal"},
            "rango": {"codigo": "1350", "texto": "Constitución"},
            "fecha_publicacion": "19781229",
        },
    ]

    ranked = tools._rank_search_results(candidates, "constitucion espanola")
    assert ranked[0]["identificador"] == "BOE-A-1978-31229"


@pytest.mark.asyncio
async def test_search_resolves_colloquial_aliases_and_article_queries():
    """Consultas naturales de LLMs ('ley del alquiler', 'constitucion articulo 14 igualdad')."""
    client = BOEHTTPClient(enable_cache=False)
    queries_seen = []

    async def fake_search(query=None, from_date=None, to_date=None, offset=0, limit=50):
        queries_seen.append(query or "")
        if "Arrendamientos Urbanos" in (query or ""):
            return {
                "data": [
                    {
                        "identificador": "BOE-A-1994-26003",
                        "titulo": "Ley 29/1994, de 24 de noviembre, de Arrendamientos Urbanos.",
                        "ambito": {"codigo": "1", "texto": "Estatal"},
                        "rango": {"codigo": "1300", "texto": "Ley"},
                        "fecha_publicacion": "19941125",
                        "vigencia_agotada": "N",
                        "estatus_derogacion": "N",
                    }
                ]
            }
        if "Constitución" in (query or "") and "Española" in (query or ""):
            return {
                "data": [
                    {
                        "identificador": "BOE-A-1978-31229",
                        "titulo": "Constitución Española.",
                        "ambito": {"codigo": "1", "texto": "Estatal"},
                        "rango": {"codigo": "1350", "texto": "Constitución"},
                        "fecha_publicacion": "19781229",
                        "vigencia_agotada": "N",
                        "estatus_derogacion": "N",
                    }
                ]
            }
        return {"data": []}

    client.search_legislation = AsyncMock(side_effect=fake_search)
    tools = LegislationTools(client)

    lau = (await tools.search_consolidated_legislation({"query": "ley del alquiler", "limit": 3}))[0].text
    assert "BOE-A-1994-26003" in lau
    assert "Arrendamientos Urbanos" in lau

    ce = (
        await tools.search_consolidated_legislation(
            {"query": "constitucion articulo 14 igualdad", "limit": 3}
        )
    )[0].text
    assert "BOE-A-1978-31229" in ce
    assert "Constitución Española" in ce


