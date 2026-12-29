"""
Tests unitarios para los requisitos de la issue #17:
- Guía `docs/ejemplos-juridicos.md` con advertencia oficial del BOE y los 5 bloques requeridos
- Enlace y advertencia en `README.md`
- Recurso MCP `boe://legal-guide` y directrices de cita en los prompts del servidor
- Escenarios verificados con las herramientas de legislación:
  1) Constitución Española art. 14 (`BOE-A-1978-31229`, vigente, sin plazos inventados)
  2) LO 3/2018 (`BOE-A-2018-16673`, vigente) frente a LO 15/1999 (`BOE-A-1999-23750`, derogada el 07/12/2018)
  3) Ejemplo negativo (art. 14 CE no fija plazo de reclamación; bloque inexistente no se inventa)
"""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from mcp_boe.server import BOEMCPServer
from mcp_boe.tools.legislation import LegislationTools
from mcp_boe.utils.http_client import BOEHTTPClient


REPO_ROOT = Path(__file__).resolve().parents[1]
GUIDE_PATH = REPO_ROOT / "docs" / "ejemplos-juridicos.md"
README_PATH = REPO_ROOT / "README.md"


# ---------------------------------------------------------------------------
# 1. Documentación: docs/ejemplos-juridicos.md y README.md
# ---------------------------------------------------------------------------

def test_ejemplos_juridicos_doc_contains_all_issue17_sections():
    assert GUIDE_PATH.is_file(), "Falta docs/ejemplos-juridicos.md"
    content = GUIDE_PATH.read_text(encoding="utf-8")

    # Advertencia oficial del BOE y enlace a FAQ consolidada
    assert "https://www.boe.es/datosabiertos/faq/consolidada.php" in content
    assert "meramente informativo" in content.lower()
    assert "no tiene valor jurídico" in content.lower() or "carece de valor jurídico" in content.lower()
    assert "publicación oficial" in content.lower()

    # 1. Formato de cita recomendado
    assert "Formato de cita recomendado" in content
    assert "BOE-A-" in content

    # 2. Norma vigente y cita precisa: CE art. 14
    assert "BOE-A-1978-31229" in content
    assert "Constitución Española" in content
    assert "artículo 14" in content.lower() or "art. 14" in content.lower()
    assert "a14" in content

    # 3. Vigente frente a derogada: LO 3/2018 vs LO 15/1999
    assert "BOE-A-2018-16673" in content
    assert "BOE-A-1999-23750" in content
    assert "7 de diciembre de 2018" in content
    assert "disposición adicional decimocuarta" in content.lower()

    # 4. Ejemplo negativo: art. 14 CE no establece plazo
    assert "no establece ningún plazo" in content.lower()

    # 5. Checklist antes de citar (vigencia, literalidad, transitorias, enlace, contraste oficial, privacidad)
    assert "Checklist" in content
    assert "datos personales de clientes" in content.lower() or "clientes" in content.lower()


def test_readme_links_legal_guide_and_warns_about_consolidated_text():
    readme = README_PATH.read_text(encoding="utf-8")
    assert "docs/ejemplos-juridicos.md" in readme
    assert "https://www.boe.es/datosabiertos/faq/consolidada.php" in readme
    assert "boe://legal-guide" in readme
    assert "meramente informativo" in readme.lower()


# ---------------------------------------------------------------------------
# 2. Recurso MCP `boe://legal-guide` y prompts del servidor
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_server_exposes_legal_guide_resource_and_fallback():
    server = BOEMCPServer()

    guide = await server._read_resource_content("boe://legal-guide")
    assert "https://www.boe.es/datosabiertos/faq/consolidada.php" in guide
    assert "BOE-A-1978-31229" in guide
    assert "BOE-A-2018-16673" in guide
    assert "BOE-A-1999-23750" in guide

    # También está referenciado en boe://help
    help_text = await server._read_resource_content("boe://help")
    assert "boe://legal-guide" in help_text


@pytest.mark.asyncio
async def test_legal_guide_fallback_when_docs_file_missing(monkeypatch):
    """En instalaciones wheel sin carpeta docs/, debe devolver la guía integrada."""
    from pathlib import Path as _Path

    monkeypatch.setattr(_Path, "is_file", lambda self: False)
    server = BOEMCPServer()
    fallback = server._get_legal_guide_content()
    assert "https://www.boe.es/datosabiertos/faq/consolidada.php" in fallback
    assert "meramente informativo" in fallback.lower()
    assert "datos personales de clientes" in fallback.lower()


@pytest.mark.asyncio
async def test_mcp_prompts_include_citation_and_disclaimer_instructions():
    server = BOEMCPServer()
    # Invocar handler registrado de get_prompt a través del dict interno de MCP Server
    import mcp.types as types

    get_prompt_handler = server.server.request_handlers[types.GetPromptRequest]

    for prompt_name, args in [
        ("buscar_legislacion", {"tema": "protección de datos"}),
        ("analizar_norma", {"id_norma": "BOE-A-1978-31229"}),
        ("comparar_normas", {"id_norma_1": "BOE-A-2018-16673", "id_norma_2": "BOE-A-1999-23750"}),
    ]:
        req = types.GetPromptRequest(
            method="prompts/get",
            params=types.GetPromptRequestParams(name=prompt_name, arguments=args),
        )
        server_result = await get_prompt_handler(req)
        msg_text = server_result.root.messages[0].content.text
        assert "meramente informativo" in msg_text.lower()


# ---------------------------------------------------------------------------
# 3. Escenarios jurídicos verificados sobre las herramientas de legislación
# ---------------------------------------------------------------------------

CE_METADATA = {
    "data": {
        "identificador": "BOE-A-1978-31229",
        "titulo": "Constitución Española.",
        "fecha_publicacion": "19781229",
        "fecha_vigencia": "19781229",
        "departamento": {"codigo": "7723", "texto": "Cortes Generales"},
        "rango": {"codigo": "1350", "texto": "Constitución"},
        "estatus_derogacion": "N",
        "vigencia_agotada": "N",
        "estado_consolidacion": {"codigo": "1", "texto": "Finalizado"},
        "url_html_consolidada": "https://www.boe.es/buscar/act.php?id=BOE-A-1978-31229",
    }
}

CE_ART14_BLOCK = {
    "data": {
        "bloque": {
            "id": "a14",
            "tipo": "precepto",
            "titulo": "Artículo 14",
            "version": [
                {
                    "id_norma": "BOE-A-1978-31229",
                    "fecha_publicacion": "19781229",
                    "fecha_vigencia": "19781229",
                    "contenido_html": (
                        "<p>Los españoles son iguales ante la ley, sin que pueda prevalecer "
                        "discriminación alguna por razón de nacimiento, raza, sexo, religión, "
                        "opinión o cualquier otra condición o circunstancia personal o social.</p>"
                    ),
                }
            ],
        }
    }
}

LOPDGDD_METADATA = {
    "data": {
        "identificador": "BOE-A-2018-16673",
        "titulo": "Ley Orgánica 3/2018, de 5 de diciembre, de Protección de Datos Personales y garantía de los derechos digitales.",
        "fecha_publicacion": "20181206",
        "fecha_vigencia": "20181207",
        "departamento": {"codigo": "7723", "texto": "Jefatura del Estado"},
        "rango": {"codigo": "1250", "texto": "Ley Orgánica"},
        "estatus_derogacion": "N",
        "vigencia_agotada": "N",
        "estado_consolidacion": {"codigo": "1", "texto": "Finalizado"},
        "url_html_consolidada": "https://www.boe.es/buscar/act.php?id=BOE-A-2018-16673",
    }
}

LOPD_1999_METADATA = {
    "data": {
        "identificador": "BOE-A-1999-23750",
        "titulo": "Ley Orgánica 15/1999, de 13 de diciembre, de Protección de Datos de Carácter Personal.",
        "fecha_publicacion": "19991214",
        "fecha_vigencia": "20000114",
        "estatus_derogacion": "S",
        "fecha_derogacion": "20181207",
        "vigencia_agotada": "N",
        "departamento": {"codigo": "7723", "texto": "Jefatura del Estado"},
        "rango": {"codigo": "1250", "texto": "Ley Orgánica"},
        "estado_consolidacion": {"codigo": "1", "texto": "Finalizado"},
        "url_html_consolidada": "https://www.boe.es/buscar/act.php?id=BOE-A-1999-23750",
    }
}

LOPD_1999_ANALYSIS = {
    "data": {
        "referencias": {
            "anteriores": [],
            "posteriores": [
                {
                    "id_norma": "BOE-A-2018-16673",
                    "relacion": {"codigo": "210", "texto": "SE DEROGA"},
                    "texto": (
                        "en la forma indicada, por Ley Orgánica 3/2018, de 5 de diciembre, "
                        "sin perjuicio de lo previsto en su disposición adicional decimocuarta."
                    ),
                }
            ],
        }
    }
}


@pytest.mark.asyncio
async def test_case1_and_case3_ce_art14_literal_text_and_no_invented_deadline():
    """Caso 1 (vigente, cita precisa) y Caso 3 (ejemplo negativo: sin plazo en art. 14)."""
    client = MagicMock()

    async def fake_get_law(law_id, section):
        if law_id == "BOE-A-1978-31229" and section == "metadatos":
            return CE_METADATA
        if law_id == "BOE-A-1978-31229" and section == "texto/bloque/a14":
            return CE_ART14_BLOCK
        return {"data": None}

    client.get_law_by_id = AsyncMock(side_effect=fake_get_law)
    tools = LegislationTools(client)

    meta = (await tools.get_law_metadata({"law_id": "BOE-A-1978-31229"}))[0].text
    assert "Vigente" in meta
    assert "BOE-A-1978-31229" in meta
    assert "https://www.boe.es/buscar/act.php?id=BOE-A-1978-31229" in meta

    block = (await tools.get_law_text_block({"law_id": "BOE-A-1978-31229", "block_id": "a14"}))[0].text
    assert "Los españoles son iguales ante la ley" in block
    assert "plazo" not in block.lower()

    # Bloque inexistente no devuelve contenido inventado
    missing = (await tools.get_law_text_block({"law_id": "BOE-A-1978-31229", "block_id": "a999"}))[0].text
    assert "No se encontró el bloque" in missing


@pytest.mark.asyncio
async def test_case2_vigente_vs_derogada_lopdgdd_and_lopd_1999():
    """Caso 2: LO 3/2018 vigente frente a LO 15/1999 derogada el 07/12/2018."""
    client = BOEHTTPClient(enable_cache=False)

    async def fake_get_law(law_id, section=None):
        if law_id == "BOE-A-2018-16673" and section == "metadatos":
            return LOPDGDD_METADATA
        if law_id == "BOE-A-1999-23750" and section == "metadatos":
            return LOPD_1999_METADATA
        if law_id == "BOE-A-1999-23750" and section == "analisis":
            return LOPD_1999_ANALYSIS
        return {"data": None}

    client.get_law_by_id = AsyncMock(side_effect=fake_get_law)
    client.search_legislation = AsyncMock(
        return_value={"data": [LOPDGDD_METADATA["data"], LOPD_1999_METADATA["data"]]}
    )
    tools = LegislationTools(client)

    # Metadatos distinguen claramente vigente vs derogada + fecha de derogación
    meta_vigente = (await tools.get_law_metadata({"law_id": "BOE-A-2018-16673"}))[0].text
    assert "✅ **Vigente**" in meta_vigente

    meta_derogada = (await tools.get_law_metadata({"law_id": "BOE-A-1999-23750"}))[0].text
    assert "🚫 **Derogada**" in meta_derogada
    assert "07/12/2018" in meta_derogada

    # Relaciones muestran la derogación por LO 3/2018 y la disposición adicional decimocuarta
    rel = (
        await tools.find_related_laws(
            {"law_id": "BOE-A-1999-23750", "relation_type": "derogated_by"}
        )
    )[0].text
    assert "BOE-A-2018-16673" in rel
    assert "disposición adicional decimocuarta" in rel.lower()

    # Por defecto search_consolidated_legislation filtra la norma derogada
    search_default = (
        await tools.search_consolidated_legislation({"query": "Protección de Datos"})
    )[0].text
    assert "BOE-A-2018-16673" in search_default
    assert "BOE-A-1999-23750" not in search_default

    # Con include_derogated=True aparece marcada como Derogada
    search_all = (
        await tools.search_consolidated_legislation(
            {"query": "Protección de Datos", "include_derogated": True}
        )
    )[0].text
    assert "BOE-A-2018-16673" in search_all
    assert "BOE-A-1999-23750" in search_all
    assert "Derogada" in search_all


@pytest.mark.asyncio
async def test_real_boe_api_wrapped_analisis_unwraps_references_and_materias():
    """Regresión: la API real del BOE envuelve /analisis en [{"posterior": [...]}] y [{"materia": {...}}]."""
    client = BOEHTTPClient(enable_cache=False)
    client.get = AsyncMock(return_value={
        "status": {"code": "200", "text": "ok"},
        "data": [
            {
                "materias": [
                    {"materia": {"codigo": "6000", "texto": "Registro General de Protección de Datos"}}
                ],
                "notas": [
                    {"nota": {"texto": "Nota oficial de vigencia."}}
                ],
                "referencias": {
                    "anteriores": [
                        {
                            "anterior": [
                                {
                                    "id_norma": "BOE-A-1992-24189",
                                    "relacion": {"codigo": "210", "texto": "DEROGA"},
                                    "texto": "la Ley Orgánica 5/1992, de 29 de octubre",
                                }
                            ]
                        }
                    ],
                    "posteriores": [
                        {
                            "posterior": [
                                {
                                    "id_norma": "BOE-A-2018-16673",
                                    "relacion": {"codigo": "210", "texto": "SE DEROGA"},
                                    "texto": "con las excepciones indicadas, por Ley Orgánica 3/2018, de 5 de diciembre",
                                }
                            ]
                        }
                    ],
                },
            }
        ],
    })

    tools = LegislationTools(client)
    rel = (
        await tools.find_related_laws(
            {"law_id": "BOE-A-1999-23750", "relation_type": "derogated_by"}
        )
    )[0].text
    assert "BOE-A-2018-16673" in rel
    assert "SE DEROGA" in rel
    assert "Ley Orgánica 3/2018" in rel

    from mcp_boe.tools.auxiliary import AuxiliaryTools
    client.get_auxiliary_table = AsyncMock(return_value={"data": {"entradas": []}})
    aux = AuxiliaryTools(client)
    topics = (await aux.list_topics_for_law({"law_id": "BOE-A-1999-23750"}))[0].text
    assert "Registro General de Protección de Datos" in topics
    assert "6000" in topics


# ---------------------------------------------------------------------------
# 4. Ampliación sugerida: LEC arts. 394 y 245 + trazabilidad temporal
# ---------------------------------------------------------------------------

def test_ejemplos_juridicos_includes_lec_costs_and_temporal_traceability():
    content = GUIDE_PATH.read_text(encoding="utf-8")

    # Ejemplo procesal de costas LEC (arts. 394 y 245) + reforma LO 1/2025
    assert "BOE-A-2000-323" in content
    assert "a394" in content
    assert "a245" in content
    assert "a244" in content
    assert "BOE-A-2025-76" in content
    assert "03/04/2025" in content
    assert "24.000 euros" in content
    assert "exoneración o moderación" in content.lower()

    # Trazabilidad temporal explícita (fecha de actualización consolidada y consulta)
    assert "actualizado el" in content.lower()
    assert "consultado el" in content.lower() or "consultada el" in content.lower()


@pytest.mark.asyncio
async def test_lec_costs_temporal_traceability_in_metadata_and_block():
    """Verifica trazabilidad temporal en get_law_metadata y get_law_text_block con LEC art. 394."""
    client = MagicMock()

    lec_meta = {
        "data": {
            "identificador": "BOE-A-2000-323",
            "titulo": "Ley 1/2000, de 7 de enero, de Enjuiciamiento Civil.",
            "fecha_publicacion": "20000108",
            "fecha_vigencia": "20010108",
            "fecha_actualizacion": "20261130T134005Z",
            "departamento": {"codigo": "7723", "texto": "Jefatura del Estado"},
            "rango": {"codigo": "1300", "texto": "Ley"},
            "estatus_derogacion": "N",
            "vigencia_agotada": "N",
            "estado_consolidacion": {"codigo": "3", "texto": "Finalizado"},
            "url_html_consolidada": "https://www.boe.es/buscar/act.php?id=BOE-A-2000-323",
        }
    }

    lec_a394 = {
        "data": {
            "bloque": {
                "id": "a394",
                "tipo": "precepto",
                "titulo": "Artículo 394",
                "version": [
                    {
                        "id_norma": "BOE-A-2025-76",
                        "fecha_publicacion": "20250103",
                        "fecha_vigencia": "20250403",
                        "contenido_html": (
                            "<p>Las pretensiones inestimables se valorarán en 24.000 euros.</p>"
                        ),
                    },
                    {
                        "id_norma": "BOE-A-2001-24625",
                        "fecha_publicacion": "20011227",
                        "fecha_vigencia": "20020101",
                        "contenido_html": (
                            "<p>Las pretensiones inestimables se valorarán en 18.000 euros.</p>"
                        ),
                    },
                ],
            }
        }
    }

    async def fake_get_law(law_id, section):
        if section == "metadatos":
            return lec_meta
        if section == "texto/bloque/a394":
            return lec_a394
        return {"data": None}

    client.get_law_by_id = AsyncMock(side_effect=fake_get_law)
    tools = LegislationTools(client)

    # Metadatos deben mostrar la fecha de última actualización consolidada
    meta_text = (await tools.get_law_metadata({"law_id": "BOE-A-2000-323"}))[0].text
    assert "Última actualización consolidada:** 30/11/2026" in meta_text

    # Versión actual del bloque distingue fecha_vigencia vs fecha_publicacion y norma modificadora
    current_text = (
        await tools.get_law_text_block({"law_id": "BOE-A-2000-323", "block_id": "a394"})
    )[0].text
    assert "en vigor desde 03/04/2025" in current_text
    assert "publicada el 03/01/2025" in current_text
    assert "BOE-A-2025-76" in current_text
    assert "24.000 euros" in current_text
    assert "(pub. 03/01/2025)" in current_text

    # Consulta point-in-time anterior al 03/04/2025 devuelve la redacción de 18.000 euros
    hist_text = (
        await tools.get_law_text_block(
            {"law_id": "BOE-A-2000-323", "block_id": "a394", "date": "20240101"}
        )
    )[0].text
    assert "18.000 euros" in hist_text
    assert "24.000 euros" not in hist_text
    assert "01/01/2002" in hist_text


