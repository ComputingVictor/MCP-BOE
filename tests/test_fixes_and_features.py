"""
Tests de regresión para los bugs corregidos y las nuevas features:
- get_consolidated_law(include_full_text=True) extrae texto desde versiones[0]
- Filtro `sections` por código en watch_boe_changes y group_summary_by_department
- Fechas en español independientes del locale
- Descarga paralela en sumarios multi-día
- Diff unificado real en compare_law_versions (incluso > 200 chars)
- Consulta histórica point-in-time (`date`) en get_law_text_block
- Escalado de búsqueda en search_consolidated_legislation y herramientas base
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from mcp_boe.models.boe_models import APIError
from mcp_boe.tools.legislation import LegislationTools
from mcp_boe.tools.summaries import SummaryTools


# ---------------------------------------------------------------------------
# 1. Bug: get_consolidated_law(include_full_text=True) antes devolvía vacío
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_consolidated_law_full_text_renders_version_content(mock_http_client):
    tools = LegislationTools(mock_http_client)
    res = await tools.get_consolidated_law({
        "law_id": "BOE-A-2015-10566",
        "include_metadata": True,
        "include_analysis": True,
        "include_full_text": True,
    })
    text = res[0].text
    assert "Artículo 1. Objeto." in text
    assert "establecer y regular los principios" in text
    assert "se aplican al sector público" in text
    # Fechas en español (02 de octubre de 2015, no October)
    assert "02 de octubre de 2015" in text
    assert "October" not in text


# ---------------------------------------------------------------------------
# 2. Bug: filtro `sections` por código ("1", "3") en watch y group_summary
# ---------------------------------------------------------------------------

MULTI_SECTION_SUMMARY = {
    "data": {
        "sumario": {
            "diario": [
                {
                    "numero": "130",
                    "sumario_diario": {
                        "identificador": "BOE-S-2024-130",
                        "url_pdf": "https://www.boe.es/boe/dias/2024/05/29/sumario.pdf",
                        "size_kbytes": 500,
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
                                            "identificador": "BOE-A-2024-1001",
                                            "titulo": "Ley de subvenciones públicas",
                                            "url_pdf": "https://www.boe.es/boe/dias/2024/05/29/pdfs/BOE-A-2024-1001.pdf",
                                        }
                                    ],
                                }
                            ],
                        },
                        {
                            "codigo": "3",
                            "nombre": "III. Otras disposiciones",
                            "departamento": [
                                {
                                    "codigo": "1430",
                                    "nombre": "Ministerio de Justicia",
                                    "item": [
                                        {
                                            "identificador": "BOE-A-2024-3003",
                                            "titulo": "Resolución de subvenciones judiciales",
                                            "url_pdf": "https://www.boe.es/boe/dias/2024/05/29/pdfs/BOE-A-2024-3003.pdf",
                                        }
                                    ],
                                }
                            ],
                        },
                    ],
                }
            ]
        }
    }
}


@pytest.mark.asyncio
async def test_watch_boe_changes_filters_by_section_code():
    client = MagicMock()
    client.get_boe_summary = AsyncMock(return_value=MULTI_SECTION_SUMMARY)
    tools = SummaryTools(client)

    res = await tools.watch_boe_changes({
        "days_back": 2,
        "keywords": "subvenciones",
        "sections": "1",
    })
    text = res[0].text
    assert "BOE-A-2024-1001" in text
    assert "BOE-A-2024-3003" not in text


@pytest.mark.asyncio
async def test_group_summary_by_department_filters_by_section_code():
    client = MagicMock()
    client.get_boe_summary = AsyncMock(return_value=MULTI_SECTION_SUMMARY)
    tools = SummaryTools(client)

    res = await tools.group_summary_by_department({
        "from_date": "20240529",
        "to_date": "20240529",
        "sections": "3",
    })
    text = res[0].text
    assert "Ministerio de Justicia" in text
    assert "BOE-A-2024-3003" in text
    assert "Jefatura del Estado" not in text


# ---------------------------------------------------------------------------
# 3. Fechas en español y sumarios base (BOE, BORME, weekly, recent)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_boe_and_borme_summaries_use_spanish_dates(mock_http_client):
    mock_http_client.get_borme_summary = AsyncMock(
        return_value=mock_http_client.get_boe_summary.side_effect.__self__
        if hasattr(mock_http_client.get_boe_summary.side_effect, "__self__")
        else MULTI_SECTION_SUMMARY
    )
    tools = SummaryTools(mock_http_client)

    res_boe = await tools.get_boe_summary({"date": "20240529"})
    assert "29 de mayo de 2024" in res_boe[0].text
    assert "Miércoles" in res_boe[0].text
    assert "May" not in res_boe[0].text
    assert "Wednesday" not in res_boe[0].text

    res_borme = await tools.get_borme_summary({"date": "20240529"})
    assert "29 de mayo de 2024" in res_borme[0].text
    assert "Miércoles" in res_borme[0].text


@pytest.mark.asyncio
async def test_weekly_summary_and_recent_boe_handle_holidays_in_parallel():
    client = MagicMock()

    async def fake_summary(date_str):
        if date_str == "20240528":
            raise APIError(codigo=404, mensaje="Festivo")
        return MULTI_SECTION_SUMMARY

    client.get_boe_summary = AsyncMock(side_effect=fake_summary)
    tools = SummaryTools(client)

    weekly = await tools.get_weekly_summary({"start_date": "20240527"})
    wtext = weekly[0].text
    assert "Lunes" in wtext
    assert "Martes:** Sin publicación" in wtext
    assert "Monday" not in wtext

    recent = await tools.search_recent_boe({"days_back": 3, "search_terms": "subvenciones"})
    assert "BOE-A-2024-1001" in recent[0].text


# ---------------------------------------------------------------------------
# 4. Feature: diff unificado real en compare_law_versions (>200 chars)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_compare_law_versions_shows_real_diff_past_200_chars():
    long_intro = "Esta disposición regula los principios generales del procedimiento. " * 6
    client = MagicMock()
    client.get_law_by_id = AsyncMock(return_value={
        "data": {
            "texto": [
                {
                    "id": "a10",
                    "tipo": "precepto",
                    "titulo": "Artículo 10. Plazos.",
                    "versiones": [
                        {
                            "id_norma": "BOE-A-2023-999",
                            "fecha_publicacion": "20230501",
                            "fecha_vigencia": "20230601",
                            "contenido_html": f"<p>{long_intro}</p><p>El plazo será de treinta días.</p>",
                        },
                        {
                            "id_norma": "BOE-A-2015-10566",
                            "fecha_publicacion": "20151002",
                            "fecha_vigencia": "20151103",
                            "contenido_html": f"<p>{long_intro}</p><p>El plazo será de quince días.</p>",
                        },
                    ],
                }
            ]
        }
    })

    tools = LegislationTools(client)
    res = await tools.compare_law_versions({
        "law_id": "BOE-A-2015-10566",
        "from_date": "20160101",
        "to_date": "20240101",
    })
    text = res[0].text
    assert "```diff" in text
    assert "-El plazo será de quince días." in text
    assert "+El plazo será de treinta días." in text


# ---------------------------------------------------------------------------
# 5. Feature: consulta histórica point-in-time en get_law_text_block
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_law_text_block_point_in_time_date():
    client = MagicMock()
    client.get_law_by_id = AsyncMock(return_value={
        "data": {
            "bloque": {
                "id": "a194",
                "tipo": "precepto",
                "titulo": "Artículo 194",
                "version": [
                    {
                        "id_norma": "BOE-A-2025-8567",
                        "fecha_publicacion": "20250430",
                        "fecha_vigencia": "20250501",
                        "contenido_html": "<p>d) Gran incapacidad.</p>",
                    },
                    {
                        "id_norma": "BOE-A-2015-11724",
                        "fecha_publicacion": "20151031",
                        "fecha_vigencia": "20160102",
                        "contenido_html": "<p>d) Gran invalidez.</p>",
                    },
                ],
            }
        }
    })
    tools = LegislationTools(client)

    # Fecha en 2018 -> versión de 2016
    res_old = await tools.get_law_text_block({
        "law_id": "BOE-A-2015-11724",
        "block_id": "a194",
        "date": "2018-06-15",
    })
    assert "Gran invalidez" in res_old[0].text
    assert "Gran incapacidad" not in res_old[0].text
    assert "15/06/2018" in res_old[0].text

    # Fecha en 2025 -> versión nueva
    res_new = await tools.get_law_text_block({
        "law_id": "BOE-A-2015-11724",
        "block_id": "a194",
        "date": "20250601",
    })
    assert "Gran incapacidad" in res_new[0].text

    # Fecha anterior a la entrada en vigor -> aviso claro
    res_before = await tools.get_law_text_block({
        "law_id": "BOE-A-2015-11724",
        "block_id": "a194",
        "date": "20100101",
    })
    assert "No existía ninguna versión vigente" in res_before[0].text
    assert "02/01/2016" in res_before[0].text


# ---------------------------------------------------------------------------
# 6. Búsqueda con escalado + herramientas base de legislación
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_search_consolidated_legislation_fallback_escalation():
    from mcp_boe.utils.http_client import BOEHTTPClient

    client = BOEHTTPClient(enable_cache=False)
    calls = []

    async def fake_search(query=None, **kwargs):
        calls.append(query)
        # Falla en title_phrase y title_words, acierta en fulltext
        if len(calls) < 3:
            return {"data": []}
        return {
            "data": [
                {
                    "identificador": "BOE-A-2018-16673",
                    "titulo": "Ley Orgánica 3/2018, de Protección de Datos Personales",
                    "fecha_publicacion": "20181206",
                    "departamento": {"texto": "Jefatura del Estado"},
                    "rango": {"texto": "Ley Orgánica"},
                    "vigencia_agotada": "N",
                    "estatus_derogacion": "N",
                }
            ]
        }

    client.search_legislation = AsyncMock(side_effect=fake_search)
    tools = LegislationTools(client)

    res = await tools.search_consolidated_legislation({"query": "derecho al olvido"})
    text = res[0].text
    assert len(calls) == 3
    assert "solo MENCIONAN" in text
    assert "BOE-A-2018-16673" in text


@pytest.mark.asyncio
async def test_get_law_structure_and_find_related_laws(mock_http_client):
    tools = LegislationTools(mock_http_client)

    struct = await tools.get_law_structure({"law_id": "BOE-A-2015-10566"})
    assert "Artículo 1. Objeto." in struct[0].text
    assert "Disposición derogatoria única." in struct[0].text

    rel = await tools.find_related_laws({"law_id": "BOE-A-2015-10566", "relation_type": "all"})
    assert "BOE-A-1992-26318" in rel[0].text
    assert "BOE-A-2020-3824" in rel[0].text
