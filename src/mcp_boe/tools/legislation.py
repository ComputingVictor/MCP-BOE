"""
Herramientas MCP para acceso a la legislación consolidada del BOE.

Este módulo contiene las herramientas que Claude puede usar para buscar
y obtener información sobre legislación española consolidada.
"""

import json
import logging
import re
import unicodedata
from typing import Dict, Any, List, Optional, Union
from datetime import datetime

from mcp.types import TextContent, ImageContent, EmbeddedResource, Tool

from ..utils.http_client import BOEHTTPClient, APIError
from ..utils.formatting import (
    READ_ONLY_TOOL_ANNOTATIONS,
    clean_html_to_markdown,
    format_date_short,
    format_date_spanish,
    format_timestamp_short,
    generate_unified_diff,
)
from ..models.boe_models import (
    ConsolidatedLawSearchResult,
    ConsolidatedLaw,
    SearchParameters,
    validate_boe_identifier,
    validate_date_format,
    format_date_for_api
)

logger = logging.getLogger(__name__)

# Tipos de bloque que se consideran artículos para compare/search
_ARTICLE_TIPOS = frozenset({'precepto', 'parte_dispositiva'})

# Límites de tamaño de salida para no desbordar la ventana de contexto del LLM
MAX_FULL_TEXT_CHARS = 60_000
MAX_DIFF_OUTPUT_CHARS = 40_000
DEFAULT_MAX_DIFF_CHANGES = 25

# Alias jurídicos frecuentes en lenguaje natural -> denominación oficial en el BOE
_LEGAL_ALIASES: Dict[str, str] = {
    "ce": "Constitución Española",
    "constitucion": "Constitución Española",
    "lopd": "Ley Orgánica 3/2018",
    "lopdgdd": "Ley Orgánica 3/2018",
    "ley del alquiler": "Arrendamientos Urbanos",
    "ley de alquiler": "Arrendamientos Urbanos",
    "lau": "Arrendamientos Urbanos",
    "ley de autonomos": "Estatuto del trabajo autónomo",
    "leta": "Estatuto del trabajo autónomo",
    "lec": "Ley 1/2000",
    "lecrim": "Enjuiciamiento Criminal",
    "lpac": "Ley 39/2015",
    "lrjsp": "Ley 40/2015",
    "lcsp": "Ley 9/2017",
    "ley de contratos": "Ley 9/2017",
    "lph": "Propiedad Horizontal",
    "lgss": "Real Decreto Legislativo 8/2015",
    "et": "Real Decreto Legislativo 2/2015",
    "irpf": "Ley 35/2006",
    "iva": "Ley 37/1992",
    "lgt": "Ley 58/2003",
    "ljca": "Jurisdicción Contencioso-administrativa",
    "ljs": "Jurisdicción Social",
    "trlc": "Real Decreto Legislativo 1/2020",
    "lsc": "Real Decreto Legislativo 1/2010",
}

_SEARCH_STOPWORDS = frozenset({
    "de", "del", "la", "las", "el", "los", "y", "e", "o", "en", "por", "para",
    "sobre", "con", "sin", "al", "a", "un", "una", "su", "sus",
})


class LegislationTools:
    """Herramientas para trabajar con legislación consolidada."""
    
    def __init__(self, http_client: BOEHTTPClient):
        self.client = http_client

    def get_tools(self) -> List[Tool]:
        """Retorna la lista de herramientas disponibles."""
        return [
            Tool(
                name="search_consolidated_legislation",
                description=(
                    "Busca normas en la Legislación Consolidada del BOE (leyes, códigos y reglamentos consolidados). "
                    "NOTA: NO incluye disposiciones no consolidadas del Diario del BOE (convocatorias electorales, "
                    "nombramientos, ceses, subvenciones puntuales o anuncios); para ellas usa `get_boe_summary`, "
                    "`get_boe_summary_range`, `watch_boe_changes` o `read_boe_document`. "
                    "Usa 2–4 palabras clave oficiales sin nombres propios para mejores resultados."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Términos de búsqueda (ej: 'Ley 40/2015', 'crisis sanitaria', 'procedimiento administrativo')"
                        },
                        "title": {
                            "type": "string", 
                            "description": "Búsqueda específica en el título de la norma"
                        },
                        "department_code": {
                            "type": "string",
                            "description": "Código del departamento emisor (ej: '7723' para Jefatura del Estado)"
                        },
                        "legal_range_code": {
                            "type": "string", 
                            "description": "Código del rango normativo (ej: '1300' para Ley, '1200' para Real Decreto)"
                        },
                        "matter_code": {
                            "type": "string",
                            "description": "Código de materia según vocabulario controlado del BOE"
                        },
                        "from_date": {
                            "type": "string",
                            "pattern": "^\\d{8}$",
                            "description": "Fecha de inicio de búsqueda en formato AAAAMMDD (ej: '20200101')"
                        },
                        "to_date": {
                            "type": "string", 
                            "pattern": "^\\d{8}$",
                            "description": "Fecha de fin de búsqueda en formato AAAAMMDD (ej: '20201231')"
                        },
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                            "default": 20,
                            "description": "Número máximo de resultados a devolver"
                        },
                        "offset": {
                            "type": "integer",
                            "minimum": 0,
                            "default": 0,
                            "description": "Número de resultados a saltar (para paginación)"
                        },
                        "include_derogated": {
                            "type": "boolean",
                            "default": False,
                            "description": "Incluir normas derogadas en los resultados"
                        }
                    },
                    "required": [],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="get_consolidated_law",
                description="Obtiene el texto completo y metadatos de una norma consolidada específica",
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma (ej: 'BOE-A-2015-10566')"
                        },
                        "include_metadata": {
                            "type": "boolean",
                            "default": True,
                            "description": "Incluir metadatos de la norma"
                        },
                        "include_analysis": {
                            "type": "boolean", 
                            "default": True,
                            "description": "Incluir análisis jurídico (materias, referencias, notas)"
                        },
                        "include_full_text": {
                            "type": "boolean",
                            "default": False,
                            "description": "Incluir texto consolidado completo (puede ser muy extenso)"
                        },
                        "include_eli_metadata": {
                            "type": "boolean",
                            "default": False,
                            "description": "Incluir metadatos ELI (European Legislation Identifier)"
                        }
                    },
                    "required": ["law_id"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="get_law_text_block",
                description=(
                    "Obtiene un bloque específico del texto de una norma (artículo, disposición, etc.). "
                    "Opcionalmente acepta una fecha para consultar la redacción histórica vigente en ese momento."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$", 
                            "description": "Identificador único de la norma"
                        },
                        "block_id": {
                            "type": "string",
                            "description": "ID del bloque de texto (ej: 'a1' para artículo 1, 'dd' para disposición derogatoria)"
                        },
                        "date": {
                            "type": "string",
                            "description": "Fecha opcional en formato AAAAMMDD o YYYY-MM-DD para consultar la redacción histórica vigente en esa fecha"
                        }
                    },
                    "required": ["law_id", "block_id"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="get_law_structure",
                description="Obtiene el índice/estructura de una norma (títulos de artículos, disposiciones, etc.)",
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object", 
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma"
                        }
                    },
                    "required": ["law_id"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="find_related_laws",
                description="Encuentra leyes relacionadas (que modifican, derogan o son modificadas por una norma)",
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma base"
                        },
                        "relation_type": {
                            "type": "string",
                            "enum": ["all", "modifies", "modified_by", "derogates", "derogated_by"],
                            "default": "all",
                            "description": "Tipo de relación a buscar"
                        }
                    },
                    "required": ["law_id"],
                    "additionalProperties": False
                }
            ),
            # --- Nuevas tools (grupo A) ---
            Tool(
                name="compare_law_versions",
                description=(
                    "Compara el texto de una norma entre dos fechas de consolidación distintas, "
                    "detectando artículos añadidos, modificados o eliminados. "
                    "Útil para entender qué cambió en una norma a lo largo del tiempo."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma (ej: 'BOE-A-2015-10566')"
                        },
                        "from_date": {
                            "type": "string",
                            "description": "Fecha inicial en formato AAAAMMDD o YYYY-MM-DD (ej: '20200101')"
                        },
                        "to_date": {
                            "type": "string",
                            "description": "Fecha final en formato AAAAMMDD o YYYY-MM-DD (ej: '20230101')"
                        },
                        "granularity": {
                            "type": "string",
                            "enum": ["articulo", "capitulo", "titulo"],
                            "default": "articulo",
                            "description": "Nivel al que detectar cambios (default: articulo)"
                        },
                        "max_changes": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                            "default": DEFAULT_MAX_DIFF_CHANGES,
                            "description": "Máximo de bloques con diff detallado a mostrar (el resto se listan por ID; default: 25)"
                        }
                    },
                    "required": ["law_id", "from_date", "to_date"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="search_law_articles",
                description=(
                    "Busca artículos concretos dentro de una norma que contengan un texto dado, "
                    "sin necesidad de devolver la norma entera. "
                    "Devuelve únicamente los artículos que coinciden, con un fragmento del texto relevante."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma"
                        },
                        "query": {
                            "type": "string",
                            "description": "Texto a buscar dentro de los artículos"
                        },
                        "search_in": {
                            "type": "string",
                            "enum": ["titulo", "texto", "ambos"],
                            "default": "ambos",
                            "description": "Dónde buscar: solo en el título del artículo, solo en el texto, o en ambos"
                        },
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 50,
                            "default": 20,
                            "description": "Número máximo de artículos a devolver"
                        }
                    },
                    "required": ["law_id", "query"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="get_law_metadata",
                description=(
                    "Obtiene únicamente los metadatos de una norma (rango, fecha, órgano, estado, "
                    "enlaces) sin cargar el texto completo. Más rápido que get_consolidated_law "
                    "cuando solo se necesita información descriptiva."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma (ej: 'BOE-A-2015-10566')"
                        }
                    },
                    "required": ["law_id"],
                    "additionalProperties": False
                }
            ),
            Tool(
                name="list_related_laws",
                description=(
                    "Lista las normas relacionadas con una dada, con control granular sobre "
                    "qué tipos de relaciones incluir (derogaciones, desarrollo reglamentario, "
                    "referencias genéricas). Complementa a find_related_laws con más opciones de filtrado."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^BOE-[A-Z]-\\d{4}-\\d{1,5}$",
                            "description": "Identificador único de la norma base"
                        },
                        "include_derogating": {
                            "type": "boolean",
                            "default": True,
                            "description": "Incluir relaciones de derogación"
                        },
                        "include_development": {
                            "type": "boolean",
                            "default": True,
                            "description": "Incluir relaciones de desarrollo reglamentario"
                        },
                        "include_references": {
                            "type": "boolean",
                            "default": True,
                            "description": "Incluir otras referencias"
                        }
                    },
                    "required": ["law_id"],
                    "additionalProperties": False
                }
            ),
        ]

    async def search_consolidated_legislation(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """
        Busca normas en la legislación consolidada.
        
        Args:
            arguments: Parámetros de búsqueda
            
        Returns:
            Lista de contenido de texto con los resultados
        """
        try:
            # Extraer y validar parámetros
            query = arguments.get('query')
            title = arguments.get('title')
            department_code = arguments.get('department_code')
            legal_range_code = arguments.get('legal_range_code')
            matter_code = arguments.get('matter_code')
            from_date = arguments.get('from_date')
            to_date = arguments.get('to_date')
            limit = arguments.get('limit', 20)
            offset = arguments.get('offset', 0)
            include_derogated = arguments.get('include_derogated', False)

            # Validar fechas si se proporcionan
            if from_date and not validate_date_format(from_date):
                raise ValueError(f"Formato de fecha inválido: {from_date}")
            if to_date and not validate_date_format(to_date):
                raise ValueError(f"Formato de fecha inválido: {to_date}")

            # Resolver alias jurídicos coloquiales / siglas (p. ej. "ley del alquiler", "LOPD", "IRPF")
            effective_query = query
            alias_note = ""
            if query and not title:
                q_folded = self._fold_text(query)
                mapped = _LEGAL_ALIASES.get(q_folded)
                if mapped:
                    effective_query = mapped
                    alias_note = (
                        f"> ℹ️ Búsqueda ampliada por denominación oficial en el BOE: "
                        f"«{query}» → «{mapped}».\n\n"
                    )

            # Construir query estructurada
            search_query = self.client.build_search_query(
                text=effective_query,
                title=title,
                department=department_code,
                legal_range=legal_range_code,
                matter=matter_code,
                date_from=from_date,
                date_to=to_date,
                text_mode="title_phrase"
            )

            # Cuando se busca por texto/título en la primera página (offset=0), pedimos
            # una ventana mayor de candidatos para reordenar por relevancia jurídica:
            # la API del BOE devuelve resultados sin ranking de relevancia (a menudo leyes
            # autonómicas, órdenes de modelos fiscales o leyes modificadoras primero).
            rank_term = (title or effective_query or "").strip()
            should_rank = bool(rank_term) and offset == 0
            fetch_limit = min(max(limit * 5, 50), 100) if should_rank else limit

            has_structured_query = any([effective_query, title, department_code, legal_range_code, matter_code, from_date, to_date])
            logger.info(f"Buscando legislación: query='{effective_query}', limit={limit}")
            
            response = await self.client.search_legislation(
                query=search_query if has_structured_query else None,
                offset=offset,
                limit=fetch_limit
            )

            # Procesar resultados
            results = self._extract_results(response)

            # Filtrar normas derogadas si no se solicitan
            if not include_derogated:
                results = [r for r in results if r.get('vigencia_agotada') != 'S' and r.get('estatus_derogacion') != 'S']

            fallback_note = alias_note

            async def _retry(mode: str, q_text: Optional[str] = None):
                q = self.client.build_search_query(
                    text=q_text if q_text is not None else effective_query,
                    department=department_code,
                    legal_range=legal_range_code,
                    matter=matter_code,
                    date_from=from_date,
                    date_to=to_date,
                    text_mode=mode
                )
                resp = await self.client.search_legislation(
                    query=q,
                    offset=offset,
                    limit=fetch_limit
                )
                found = self._extract_results(resp)
                if not include_derogated:
                    found = [
                        r for r in found
                        if r.get('vigencia_agotada') != 'S' and r.get('estatus_derogacion') != 'S'
                    ]
                return found

            # Si el usuario busca "Ley de <Tema>" sin número (ej: "Ley de Enjuiciamiento Civil"),
            # el título oficial en el BOE intercala número y fecha ("Ley 1/2000, de 7 de enero, de Enjuiciamiento Civil"),
            # así que la frase exacta solo captura leyes modificadoras que la citan.
            # Combinamos también la búsqueda por palabras del título para encontrar la ley principal.
            if effective_query and not title and re.match(
                r'^ley\s+(?:org[aá]nica\s+)?(?:de|del|de\s+l[ao]s?)\s+\D',
                effective_query.strip(),
                re.IGNORECASE,
            ):
                extra = await _retry("title_words")
                seen_ids = {r.get("identificador") for r in results}
                for item in extra:
                    if item.get("identificador") not in seen_ids:
                        results.append(item)
                        seen_ids.add(item.get("identificador"))

            if not results and effective_query and not title:
                if len(effective_query.split()) > 1:
                    results = await _retry("title_words")
                    if results:
                        fallback_note = alias_note + (
                            f"> ⚠️ **Ninguna norma se titula exactamente «{effective_query}».**\n"
                            f"> Estos resultados llevan todas esas palabras en el título, "
                            f"pero en otro orden.\n\n"
                        )
                if not results:
                    results = await _retry("fulltext")
                    if results:
                        fallback_note = alias_note + (
                            f"> ⚠️ **Ninguna norma se TITULA «{effective_query}».**\n"
                            f"> Estos resultados solo MENCIONAN esa expresión en su texto, así que "
                            f"pueden tratar de otra cosa. Comprueba el título antes de citarlos, y "
                            f"si buscas una norma concreta prueba con su denominación oficial.\n\n"
                        )

                # Escalón 4 (consultas largas en lenguaje natural tipo "constitucion articulo 14 igualdad"
                # o "estatuto de los trabajadores despido"): limpiar "artículo N" y buscar el núcleo del título.
                if not results:
                    cleaned_natural = re.sub(
                        r'\bart(?:[ií]culo|\.)?\s*\d+[a-z]?\b',
                        ' ',
                        effective_query,
                        flags=re.IGNORECASE,
                    )
                    tokens = [
                        w for w in cleaned_natural.split()
                        if self._fold_text(w) not in _SEARCH_STOPWORDS and len(w) > 2
                    ]
                    # Probar subconjuntos progresivos desde el inicio (ej. "constitucion", "estatuto trabajadores")
                    for take in range(min(len(tokens), 3), 0, -1):
                        sub_q = " ".join(tokens[:take])
                        sub_mapped = _LEGAL_ALIASES.get(self._fold_text(sub_q), sub_q)
                        sub_mode = "title_words" if len(sub_mapped.split()) > 1 else "title_phrase"
                        results = await _retry(sub_mode, q_text=sub_mapped)
                        if results:
                            rank_term = sub_mapped
                            fallback_note = (
                                f"> ⚠️ **No se encontraron coincidencias exactas para «{query}».**\n"
                                f"> Se amplió la búsqueda usando el núcleo «{sub_mapped}». "
                                f"Usa `search_law_articles` o `get_law_text_block` sobre la norma encontrada "
                                f"para localizar el artículo o tema concreto.\n\n"
                            )
                            break

            if should_rank and results:
                results = self._rank_search_results(results, rank_term)[:limit]
            elif results:
                results = results[:limit]

            if not results:
                # Construir sugerencias útiles basadas en lo que se buscó
                sugerencias = []
                if query:
                    palabras = [w for w in query.split() if len(w) > 3]
                    if len(palabras) > 1:
                        sugerencias.append(f"- Acorta la consulta a 2–3 palabras clave oficiales (sin nombres propios), p. ej.: `{palabras[0]}`")
                    sugerencias.append("- Usa la denominación técnica oficial en lugar de sinónimos comunes")
                    sugerencias.append("- Busca por título exacto con el parámetro `title`")
                if not include_derogated:
                    sugerencias.append("- Activa `include_derogated: true` para incluir normas derogadas")
                sugerencias.append(
                    "- Recuerda que esta herramienta solo busca en **Legislación Consolidada**; "
                    "si buscas decretos de convocatoria electoral, nombramientos, resoluciones puntuales o anuncios "
                    "del Diario del BOE, usa `get_boe_summary` / `get_boe_summary_range` / `watch_boe_changes` por fecha, "
                    "o `read_boe_document` si ya conoces el identificador `BOE-A-...`"
                )
                sugerencias.append("- Consulta `get_matters_table` o `get_legal_ranges_table` para encontrar los códigos de filtro correctos")

                criterio_desc = query or title or "los filtros especificados"
                msg = f"No se encontraron normas para «{criterio_desc}»."
                if sugerencias:
                    msg += "\n\n**Sugerencias:**\n" + "\n".join(sugerencias)
                return [TextContent(type="text", text=msg)]

            formatted_results = self._format_search_results(results, limit)

            return [TextContent(
                type="text",
                text=fallback_note + formatted_results
            )]

        except APIError as e:
            logger.error(f"Error de API buscando legislación: {e}")
            return [TextContent(
                type="text",
                text=f"Error accediendo a la API del BOE: {e.mensaje}"
            )]
        except Exception as e:
            logger.error(f"Error inesperado buscando legislación: {e}")
            return [TextContent(
                type="text", 
                text=f"Error interno: {str(e)}"
            )]

    def _extract_results(self, response: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Extrae la lista de resultados de una respuesta de la API."""
        if not response.get('data'):
            return []
        results = response['data']
        if not isinstance(results, list):
            results = [results]
        return results

    @staticmethod
    def _fold_text(text: str) -> str:
        """Normaliza texto a minúsculas sin tildes ni puntuación final para comparar relevancia."""
        nfd = unicodedata.normalize("NFD", text.lower().strip().rstrip("."))
        return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")

    def _rank_search_results(
        self, results: List[Dict[str, Any]], query_text: str
    ) -> List[Dict[str, Any]]:
        """Reordena resultados del BOE por relevancia jurídica.

        Prioriza: coincidencia exacta de título > normas estatales (salvo que la consulta
        nombre una CCAA) > normas principales frente a leyes modificadoras u órdenes de
        modelos > jerarquía normativa (Constitución > Leyes > Reales Decretos > Órdenes).
        """
        q_fold = self._fold_text(query_text)
        # Si la búsqueda es "ley de <tema>" sin número, extraer <tema> para evaluar
        # correctamente coincidencia final y posición de fórmulas modificadoras.
        m_ley_de = re.match(r'^ley\s+(?:organica\s+)?(?:de\s+l[ao]s?\s+|del\s+|de\s+)(\D.+)$', q_fold)
        topic_fold = m_ley_de.group(1).strip() if m_ley_de else q_fold
        asks_modification = any(w in q_fold for w in ("modific", "modelo", "reforma", "derog"))

        ccaa_tokens = (
            "catalun", "andaluc", "galicia", "madrid", "valencia", "pais vasco", "euskadi",
            "navarra", "aragon", "asturias", "baleares", "canarias", "cantabria",
            "castilla", "extremadura", "murcia", "rioja", "ceuta", "melilla",
        )
        asks_regional = any(tok in q_fold for tok in ccaa_tokens)

        def _score(item: Dict[str, Any]) -> tuple[int, str]:
            score = 0
            title_raw = str(item.get("titulo") or "")
            title_fold = self._fold_text(title_raw)

            # 1. Coincidencia exacta, inicio o cierre exacto del título
            if title_fold == q_fold or title_fold == topic_fold:
                score += 100
            elif title_fold.startswith(q_fold):
                score += 40
            elif topic_fold and (
                title_fold.endswith(f" {topic_fold}")
                or title_fold.endswith(f" del {topic_fold}")
                or title_fold.endswith(f" de {topic_fold}")
                or title_fold.endswith(f" de la {topic_fold}")
                or title_fold.endswith(f" de los {topic_fold}")
                or title_fold.endswith(f" por el {topic_fold}")
            ):
                score += 35
            elif q_fold and q_fold in title_fold:
                score += 15
            elif topic_fold and topic_fold in title_fold:
                score += 15

            # 2. Penalizar normas meramente modificadoras u órdenes de modelos fiscales
            # Solo penalizamos si la fórmula modificadora aparece ANTES del término buscado
            # (p. ej. "Ley ..., de modificación del Código Civil"), no cuando una ley principal
            # añade al final "... y de modificación parcial de otras leyes" (como la Ley 35/2006 del IRPF).
            if not asks_modification:
                q_pos = title_fold.find(topic_fold) if topic_fold else -1
                prefix = title_fold[:q_pos] if q_pos > 0 else title_fold
                if any(
                    phrase in prefix
                    for phrase in (
                        "por la que se modifica",
                        "por el que se modifica",
                        "de modificacion",
                        "sobre reforma",
                        "de reforma",
                        "por la que se aprueba el modelo",
                        "por la que se aprueban los modelos",
                        "de medidas fiscales",
                        "por la que se establece la deduccion",
                    )
                ):
                    score -= 35

            # 3. Priorizar ámbito estatal salvo que se pregunte por una comunidad autónoma
            ambito = item.get("ambito")
            ambito_cod = ambito.get("codigo", "") if isinstance(ambito, dict) else ""
            if not asks_regional:
                if ambito_cod == "1":
                    score += 18
                elif ambito_cod == "2":
                    score -= 8

            # 4. Jerarquía normativa
            rango = item.get("rango")
            rango_txt = self._fold_text(rango.get("texto", "") if isinstance(rango, dict) else str(rango or ""))
            if "constitucion" in rango_txt:
                score += 30
            elif "ley organica" in rango_txt or "real decreto legislativo" in rango_txt:
                score += 16
            elif rango_txt == "ley" or rango_txt.startswith("ley "):
                score += 14
            elif "real decreto-ley" in rango_txt:
                score += 10
            elif "real decreto" in rango_txt:
                score += 8
            elif "orden" in rango_txt or "resolucion" in rango_txt:
                score -= 5

            # 5. Penalizar levemente títulos muy largos y secundarios
            score += max(0, 8 - len(title_raw) // 35)

            # Desempate: más reciente primero
            pub = str(item.get("fecha_publicacion") or "")
            return (score, pub)

        return sorted(results, key=_score, reverse=True)

    def _format_search_results(self, results: List[Dict[str, Any]], limit: int) -> str:
        """Formatea los resultados de búsqueda para mostrar al usuario."""
        output = []
        
        output.append(f"## 📋 Resultados de búsqueda de legislación consolidada")
        output.append(f"**Encontradas {len(results)} normas** (mostrando hasta {limit})")
        output.append("")

        for i, result in enumerate(results, 1):
            # Información básica
            identifier = result.get('identificador', 'N/A')
            title = result.get('titulo', 'Sin título')
            
            # Metadatos importantes
            publication_date = result.get('fecha_publicacion', '')
            if publication_date and len(publication_date) == 8:
                try:
                    date_obj = datetime.strptime(publication_date, '%Y%m%d')
                    publication_date = date_obj.strftime('%d/%m/%Y')
                except ValueError:
                    pass
            
            # Información del departamento y rango
            department = ""
            if isinstance(result.get('departamento'), dict):
                department = result['departamento'].get('texto', '')
            elif isinstance(result.get('departamento'), str):
                department = result['departamento']
                
            legal_range = ""
            if isinstance(result.get('rango'), dict):
                legal_range = result['rango'].get('texto', '')
            elif isinstance(result.get('rango'), str):
                legal_range = result['rango']

            # Estado de la norma
            status_indicators = []
            if result.get('vigencia_agotada') == 'S':
                status_indicators.append("❌ Vigencia agotada")
            if result.get('estatus_derogacion') == 'S':
                status_indicators.append("🚫 Derogada")
            if result.get('estado_consolidacion', {}).get('texto') == 'Desactualizado':
                status_indicators.append("⚠️ Desactualizada")

            # Construir entrada
            output.append(f"### {i}. {legal_range}")
            output.append(f"**{title}**")
            output.append(f"- **ID:** `{identifier}`")
            output.append(f"- **Publicado:** {publication_date}")
            output.append(f"- **Departamento:** {department}")
            
            if status_indicators:
                output.append(f"- **Estado:** {' | '.join(status_indicators)}")
            
            # URL para consulta
            url = result.get('url_html_consolidada')
            if url:
                output.append(f"- **Ver en BOE:** {url}")
            
            output.append("")

        output.append("---")
        output.append("💡 **Sugerencia:** Usa `get_consolidated_law` con el ID de la norma para obtener el texto completo.")
        
        return "\n".join(output)

    async def get_consolidated_law(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """
        Obtiene una norma consolidada específica.
        
        Args:
            arguments: Parámetros de la consulta
            
        Returns:
            Lista de contenido con la información de la norma
        """
        try:
            law_id = arguments['law_id']
            include_metadata = arguments.get('include_metadata', True)
            include_analysis = arguments.get('include_analysis', True) 
            include_full_text = arguments.get('include_full_text', False)
            include_eli_metadata = arguments.get('include_eli_metadata', False)

            # Validar ID
            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            logger.info(f"Obteniendo norma consolidada: {law_id}")

            # Obtener información base
            content_parts = []
            
            if include_metadata:
                try:
                    metadata_response = await self.client.get_law_by_id(law_id, 'metadatos')
                    if metadata_response.get('data'):
                        content_parts.append(self._format_law_metadata(metadata_response['data']))
                except APIError as e:
                    if e.codigo == 404:
                        fallback = await self._try_diario_fallback(
                            law_id, include_full_text=include_full_text
                        )
                        if fallback:
                            return [TextContent(type="text", text=fallback)]
                    raise

            if include_analysis:
                try:
                    analysis_response = await self.client.get_law_by_id(law_id, 'analisis')
                    if analysis_response.get('data'):
                        content_parts.append(self._format_law_analysis(analysis_response['data']))
                except APIError:
                    # El análisis es opcional
                    pass

            if include_eli_metadata:
                try:
                    eli_response = await self.client.get_law_by_id(law_id, 'metadata-eli')
                    if eli_response.get('data'):
                        content_parts.append(self._format_eli_metadata(eli_response['data']))
                except APIError:
                    # ELI es opcional
                    pass

            if include_full_text:
                try:
                    text_response = await self.client.get_law_by_id(law_id, 'texto')
                    if text_response.get('data'):
                        content_parts.append(self._format_law_text(text_response['data'], full_text=True))
                except APIError as e:
                    content_parts.append(f"⚠️ No se pudo obtener el texto completo: {e.mensaje}")

            if not content_parts:
                return [TextContent(
                    type="text",
                    text=f"No se encontró información para la norma {law_id}"
                )]

            return [TextContent(
                type="text",
                text="\n\n".join(content_parts)
            )]

        except APIError as e:
            logger.error(f"Error de API obteniendo norma {law_id}: {e}")
            return [TextContent(
                type="text",
                text=f"Error accediendo a la norma {law_id}: {e.mensaje}"
            )]
        except Exception as e:
            logger.error(f"Error inesperado obteniendo norma {law_id}: {e}")
            return [TextContent(
                type="text",
                text=f"Error interno: {str(e)}"
            )]

    def _format_law_metadata(self, metadata: Dict[str, Any]) -> str:
        """Formatea los metadatos de una norma."""
        output = []
        output.append(f"# 📜 {metadata.get('titulo', 'Norma sin título')}")
        output.append("")
        
        # Información básica
        output.append("## Información básica")
        output.append(f"- **Identificador BOE:** `{metadata.get('identificador')}`")
        
        # Fechas importantes
        pub_date = format_date_spanish(metadata.get('fecha_publicacion', ''))
        output.append(f"- **Fecha de publicación:** {pub_date}")
        
        vigor_date = metadata.get('fecha_vigencia', '')
        if vigor_date:
            output.append(f"- **Entrada en vigor:** {format_date_spanish(vigor_date)}")

        act_date = metadata.get('fecha_actualizacion', '')
        if act_date:
            output.append(f"- **Última actualización consolidada:** {format_timestamp_short(str(act_date))}")

        # Información del emisor
        department = metadata.get('departamento', {})
        if isinstance(department, dict):
            dept_name = department.get('texto', 'Desconocido')
        else:
            dept_name = str(department)
        output.append(f"- **Departamento:** {dept_name}")
        
        legal_range = metadata.get('rango', {})
        if isinstance(legal_range, dict):
            range_name = legal_range.get('texto', 'Desconocido')
        else:
            range_name = str(legal_range)
        output.append(f"- **Rango normativo:** {range_name}")

        # Estado actual
        output.append("")
        output.append("## Estado actual")
        
        status_items = []
        if metadata.get('vigencia_agotada') == 'S':
            status_items.append("❌ **Vigencia agotada**")
        elif metadata.get('estatus_derogacion') == 'S':
            status_items.append("🚫 **Derogada**")
            deroga_date = metadata.get('fecha_derogacion', '')
            if deroga_date and len(deroga_date) == 8:
                try:
                    date_obj = datetime.strptime(deroga_date, '%Y%m%d')
                    deroga_date = date_obj.strftime('%d/%m/%Y')
                    status_items.append(f"  - Fecha de derogación: {deroga_date}")
                except ValueError:
                    pass
        else:
            status_items.append("✅ **Vigente**")
        
        consolidation_status = metadata.get('estado_consolidacion', {})
        if isinstance(consolidation_status, dict):
            cons_status = consolidation_status.get('texto', '')
            if cons_status == 'Desactualizado':
                status_items.append("⚠️ **Consolidación desactualizada**")
            elif cons_status == 'Finalizado':
                status_items.append("✅ **Consolidación actualizada**")

        output.extend(status_items)

        # Enlaces
        output.append("")
        output.append("## Enlaces")
        html_url = metadata.get('url_html_consolidada')
        if html_url:
            output.append(f"- **Texto consolidado:** {html_url}")
        
        eli_url = metadata.get('url_eli')
        if eli_url:
            output.append(f"- **ELI (European Legislation Identifier):** {eli_url}")

        return "\n".join(output)

    def _format_law_analysis(self, analysis: Dict[str, Any]) -> str:
        """Formatea el análisis jurídico de una norma."""
        output = []
        output.append("## 🔍 Análisis jurídico")
        
        # Materias
        materias = analysis.get('materias', [])
        if materias:
            output.append("")
            output.append("### Materias")
            for materia in materias:
                if isinstance(materia, dict):
                    output.append(f"- {materia.get('texto', 'Sin descripción')} (código: {materia.get('codigo', 'N/A')})")
                else:
                    output.append(f"- {materia}")

        # Referencias anteriores
        anteriores = analysis.get('referencias', {}).get('anteriores', [])
        if anteriores:
            output.append("")
            output.append("### 📖 Referencias a normas anteriores")
            for ref in anteriores:
                rel_text = ref.get('relacion', {}).get('texto', 'Relacionada con') if isinstance(ref.get('relacion'), dict) else str(ref.get('relacion', ''))
                output.append(f"- **{rel_text}:** {ref.get('texto', 'Sin descripción')}")
                if ref.get('id_norma'):
                    output.append(f"  - ID: `{ref.get('id_norma')}`")

        # Referencias posteriores  
        posteriores = analysis.get('referencias', {}).get('posteriores', [])
        if posteriores:
            output.append("")
            output.append("### 📝 Referencias a normas posteriores")
            for ref in posteriores:
                rel_text = ref.get('relacion', {}).get('texto', 'Relacionada con') if isinstance(ref.get('relacion'), dict) else str(ref.get('relacion', ''))
                output.append(f"- **{rel_text}:** {ref.get('texto', 'Sin descripción')}")
                if ref.get('id_norma'):
                    output.append(f"  - ID: `{ref.get('id_norma')}`")

        # Notas
        notas = analysis.get('notas', [])
        if notas:
            output.append("")
            output.append("### 📌 Notas")
            for i, nota in enumerate(notas, 1):
                nota_text = nota.get('texto') if isinstance(nota, dict) else str(nota)
                output.append(f"{i}. {nota_text}")

        return "\n".join(output)

    def _format_law_text(self, text_data: Dict[str, Any], full_text: bool = False) -> str:
        """Formatea el texto de una norma."""
        output = []
        output.append("## 📄 Texto consolidado")

        bloques = text_data.get('texto', [])
        if not isinstance(bloques, list):
            bloques = [bloques] if bloques else []

        if not bloques:
            return "## 📄 Texto consolidado\n\nNo hay contenido de texto disponible."

        max_bloques = len(bloques) if full_text else min(5, len(bloques))
        total_chars = 0
        bloques_incluidos = 0
        truncado_por_tamanio = False

        for bloque in bloques[:max_bloques]:
            titulo = (bloque.get('titulo') or '').strip()
            contenido = bloque.get('contenido_html', '')
            if not contenido:
                versiones = bloque.get('versiones') or bloque.get('version') or []
                if isinstance(versiones, dict):
                    versiones = [versiones]
                if isinstance(versiones, list) and versiones:
                    contenido = versiones[0].get('contenido_html', '')
            if not contenido:
                contenido = bloque.get('texto', '')

            fragmento_partes = []
            if titulo:
                fragmento_partes.append(f"\n### {titulo}")
            if contenido:
                fragmento_partes.append(self._clean_html_content(str(contenido)))
            fragmento = "\n".join(fragmento_partes)

            if full_text and total_chars + len(fragmento) > MAX_FULL_TEXT_CHARS and bloques_incluidos > 0:
                truncado_por_tamanio = True
                break

            output.extend(fragmento_partes)
            total_chars += len(fragmento)
            bloques_incluidos += 1

        if truncado_por_tamanio:
            restantes = len(bloques) - bloques_incluidos
            output.append(
                f"\n---\n*(Texto truncado a {MAX_FULL_TEXT_CHARS:,} caracteres; "
                f"quedan {restantes} bloques adicionales. Usa `paginate_law_text`, "
                f"`search_law_articles` o `get_law_text_block` para consultar el resto.)*"
            )
        elif not full_text and len(bloques) > max_bloques:
            output.append(f"\n*... ({len(bloques) - max_bloques} bloques adicionales. Use `get_law_structure` + `get_law_text_block` para acceder a secciones concretas.)*")

        return "\n".join(output)

    def _format_law_structure(self, text_data: Dict[str, Any]) -> str:
        """Formatea la estructura de una norma."""
        output = []
        output.append("## 📑 Estructura de la norma")
        
        texto_blocks = text_data.get('texto', [])
        if not texto_blocks:
            return "No hay información de estructura disponible."
        
        for block in texto_blocks:
            block_id = block.get('id', 'N/A')
            titulo = block.get('titulo', 'Sin título')
            tipo = block.get('tipo', 'desconocido')
            
            # Formatear según el tipo
            if tipo == 'precepto':
                output.append(f"- **{titulo}** (`{block_id}`)")
            elif tipo == 'preambulo':
                output.append(f"- 📝 **{titulo}** (`{block_id}`)")
            elif tipo == 'parte_dispositiva':
                output.append(f"- ⚖️ **{titulo}** (`{block_id}`)")
            else:
                output.append(f"- **{titulo}** (`{block_id}`)")
        
        output.append("")
        output.append("💡 Use `get_law_text_block` con el ID entre paréntesis para obtener el contenido específico.")
        
        return "\n".join(output)

    def _format_eli_metadata(self, eli_data: Dict[str, Any]) -> str:
        """Formatea los metadatos ELI acotando el tamaño para no saturar el contexto del LLM."""
        output = []
        output.append("## 🇪🇺 Metadatos ELI (European Legislation Identifier)")
        output.append("")
        output.append("Los metadatos ELI proporcionan identificación estándar europea para legislación.")
        output.append("")
        serialized = json.dumps(eli_data, indent=2, ensure_ascii=False)
        max_eli_chars = 6_000
        if len(serialized) > max_eli_chars:
            serialized = serialized[:max_eli_chars] + "\n... (truncado)"
        output.append(f"```json\n{serialized}\n```")

        return "\n".join(output)

    async def get_law_text_block(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """
        Obtiene un bloque específico del texto de una norma.
        
        Args:
            arguments: Parámetros con law_id, block_id y opcionalmente date
            
        Returns:
            Lista de contenido con el bloque de texto
        """
        try:
            law_id = arguments['law_id']
            block_id = arguments['block_id']
            target_date_raw = arguments.get('date')

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            target_date: Optional[str] = None
            if target_date_raw:
                target_date = format_date_for_api(target_date_raw)

            logger.info(
                f"Obteniendo bloque {block_id} de norma {law_id}"
                + (f" a fecha {target_date}" if target_date else "")
            )

            # Obtener el bloque específico
            response = await self.client.get_law_by_id(law_id, f'texto/bloque/{block_id}')
            
            if not response.get('data'):
                return [TextContent(
                    type="text",
                    text=f"No se encontró el bloque '{block_id}' en la norma {law_id}"
                )]

            block_data = response['data']
            formatted_block = self._format_text_block(
                block_data, law_id, block_id, target_date=target_date
            )

            return [TextContent(
                type="text",
                text=formatted_block
            )]

        except APIError as e:
            logger.error(f"Error de API obteniendo bloque {block_id} de {law_id}: {e}")
            return [TextContent(
                type="text",
                text=f"Error accediendo al bloque: {e.mensaje}"
            )]
        except Exception as e:
            logger.error(f"Error inesperado obteniendo bloque: {e}")
            return [TextContent(
                type="text",
                text=f"Error interno: {str(e)}"
            )]

    def _format_text_block(
        self,
        block_data: Dict[str, Any],
        law_id: str,
        block_id: str,
        target_date: Optional[str] = None,
    ) -> str:
        """Formatea un bloque de texto de una norma (actual o histórico en target_date)."""
        output = []
        
        # Información del bloque
        block_info = block_data.get('bloque', block_data)
        titulo = block_info.get('titulo', f'Bloque {block_id}')
        tipo = block_info.get('tipo', 'desconocido')
        
        output.append(f"# 📄 {titulo}")
        output.append(f"**Norma:** `{law_id}` | **Bloque:** `{block_id}` | **Tipo:** {tipo}")
        output.append("")

        # Versiones del bloque
        versiones = block_info.get('version', [])
        if not isinstance(versiones, list):
            versiones = [versiones]

        if not versiones:
            return "No se encontró contenido para este bloque."

        # Seleccionar versión actual o la vigente en target_date
        if target_date:
            version_seleccionada = self._get_active_version(versiones, target_date)
            if version_seleccionada is None:
                fechas_disponibles = sorted(
                    v.get('fecha_vigencia') or v.get('fecha_publicacion', '')
                    for v in versiones
                    if v.get('fecha_vigencia') or v.get('fecha_publicacion')
                )
                primera = format_date_short(fechas_disponibles[0]) if fechas_disponibles else "desconocida"
                return (
                    f"# 📄 {titulo}\n"
                    f"**Norma:** `{law_id}` | **Bloque:** `{block_id}`\n\n"
                    f"⚠️ No existía ninguna versión vigente de este bloque el **{format_date_short(target_date)}** "
                    f"(primera versión disponible desde {primera})."
                )
            fecha_vig = format_date_short(
                version_seleccionada.get('fecha_vigencia')
                or version_seleccionada.get('fecha_publicacion', '')
            )
            output.append(
                f"**Versión vigente a {format_date_short(target_date)}** "
                f"(en vigor desde {fecha_vig}, norma `{version_seleccionada.get('id_norma', 'N/A')}`):"
            )
        else:
            version_seleccionada = versiones[0]
            raw_vig = version_seleccionada.get('fecha_vigencia', '')
            raw_pub = version_seleccionada.get('fecha_publicacion', '')
            id_norma_v = version_seleccionada.get('id_norma', '')
            fecha_vig = format_date_short(raw_vig or raw_pub)
            fecha_pub = format_date_short(raw_pub)
            meta_parts = [f"en vigor desde {fecha_vig}"]
            if raw_vig and raw_pub and raw_vig != raw_pub:
                meta_parts.append(f"publicada el {fecha_pub}")
            if id_norma_v:
                meta_parts.append(f"norma `{id_norma_v}`")
            output.append(f"**Versión actual** ({', '.join(meta_parts)}):")

        output.append("")

        # Contenido HTML del bloque
        contenido_html = version_seleccionada.get('contenido_html', '')
        if not contenido_html:
            # Buscar en elementos hijos del XML
            for key, value in version_seleccionada.items():
                if isinstance(value, str) and len(value) > 50:
                    contenido_html = value
                    break

        if contenido_html:
            clean_text = self._clean_html_content(contenido_html)
            output.append(clean_text)
        else:
            output.append("*No se pudo extraer el contenido del bloque.*")

        # Si hay múltiples versiones, mostrar historial
        if len(versiones) > 1:
            output.append("")
            output.append("## 📅 Historial de versiones")
            for i, version in enumerate(versiones):
                raw_v_vig = version.get('fecha_vigencia', '')
                raw_v_pub = version.get('fecha_publicacion', '')
                fecha = format_date_short(raw_v_vig or raw_v_pub or 'N/A')
                pub_suffix = (
                    f" (pub. {format_date_short(raw_v_pub)})"
                    if raw_v_vig and raw_v_pub and raw_v_vig != raw_v_pub
                    else ""
                )
                id_norma = version.get('id_norma', 'N/A')
                output.append(f"{i + 1}. **{fecha}**{pub_suffix} - Norma modificadora: `{id_norma}`")

        return "\n".join(output)

    def _clean_html_content(self, html_content: str) -> str:
        """Limpia contenido HTML para mostrar texto Markdown legible."""
        return clean_html_to_markdown(html_content)

    async def get_law_structure(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """
        Obtiene la estructura/índice de una norma.
        
        Args:
            arguments: Parámetros con law_id
            
        Returns:
            Lista de contenido con la estructura de la norma
        """
        try:
            law_id = arguments['law_id']

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            logger.info(f"Obteniendo estructura de norma {law_id}")

            # Obtener índice de la norma
            response = await self.client.get_law_by_id(law_id, 'texto/indice')
            
            if not response.get('data'):
                return [TextContent(
                    type="text",
                    text=f"No se encontró estructura para la norma {law_id}"
                )]

            structure_data = response['data']
            formatted_structure = self._format_detailed_structure(structure_data, law_id)

            return [TextContent(
                type="text",
                text=formatted_structure
            )]

        except APIError as e:
            logger.error(f"Error de API obteniendo estructura de {law_id}: {e}")
            return [TextContent(
                type="text",
                text=f"Error accediendo a la estructura: {e.mensaje}"
            )]
        except Exception as e:
            logger.error(f"Error inesperado obteniendo estructura: {e}")
            return [TextContent(
                type="text",
                text=f"Error interno: {str(e)}"
            )]

    def _format_detailed_structure(self, structure_data: Dict[str, Any], law_id: str) -> str:
        """Formatea la estructura detallada de una norma."""
        output = []
        output.append(f"# 📑 Estructura de la norma `{law_id}`")
        output.append("")

        # Procesar bloques del índice
        bloques = structure_data.get('bloque', [])
        if not isinstance(bloques, list):
            bloques = [bloques]

        if not bloques:
            return "No se encontró información de estructura."

        # Agrupar por tipo de bloque
        tipos_bloques: Dict[str, List[Dict[str, Any]]] = {}
        for bloque in bloques:
            block_id = bloque.get('id', 'N/A')
            titulo = (bloque.get('titulo') or '').strip() or block_id
            fecha_act = bloque.get('fecha_actualizacion', '')
            
            # Determinar tipo de contenido
            if block_id.startswith('a'):
                tipo = "📄 Articulado"
            elif block_id.startswith('d') and 'd' in block_id[1:]:
                tipo = "📋 Disposiciones Derogatorias"
            elif block_id.startswith('d') and 'f' in block_id:
                tipo = "📝 Disposiciones Finales"
            elif block_id.startswith('d') and 'a' in block_id:
                tipo = "➕ Disposiciones Adicionales"
            elif block_id.startswith('d') and 't' in block_id:
                tipo = "🔄 Disposiciones Transitorias"
            elif 'preambulo' in titulo.lower() or block_id == 'pr':
                tipo = "📖 Preámbulo"
            elif 'anexo' in titulo.lower():
                tipo = "📎 Anexos"
            else:
                tipo = "📄 Otras disposiciones"

            if tipo not in tipos_bloques:
                tipos_bloques[tipo] = []
            
            tipos_bloques[tipo].append({
                'id': block_id,
                'titulo': titulo,
                'fecha_actualizacion': fecha_act
            })

        # Ordenar tipos para mostrar en orden lógico
        orden_tipos = [
            "📖 Preámbulo",
            "📄 Articulado", 
            "➕ Disposiciones Adicionales",
            "🔄 Disposiciones Transitorias",
            "📋 Disposiciones Derogatorias",
            "📝 Disposiciones Finales",
            "📎 Anexos",
            "📄 Otras disposiciones"
        ]

        for tipo in orden_tipos:
            if tipo in tipos_bloques:
                output.append(f"## {tipo}")
                output.append("")
                
                for bloque in tipos_bloques[tipo]:
                    fecha_act = bloque['fecha_actualizacion']
                    if fecha_act and len(fecha_act) == 8:
                        try:
                            date_obj = datetime.strptime(fecha_act, '%Y%m%d')
                            fecha_act = date_obj.strftime('%d/%m/%Y')
                        except ValueError:
                            pass
                    
                    output.append(f"- **{bloque['titulo']}** (`{bloque['id']}`)")
                    if fecha_act:
                        output.append(f"  - *Última actualización: {fecha_act}*")
                
                output.append("")

        output.append("---")
        output.append("💡 **Instrucciones:**")
        output.append("- Use `get_law_text_block` con el ID entre paréntesis para obtener el contenido específico")
        output.append("- Los IDs más comunes: `a1` (artículo 1), `dd` (disposición derogatoria), `df` (disposición final)")
        
        return "\n".join(output)

    async def find_related_laws(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """
        Encuentra leyes relacionadas con una norma específica.
        
        Args:
            arguments: Parámetros con law_id y relation_type
            
        Returns:
            Lista de contenido con las normas relacionadas
        """
        try:
            law_id = arguments['law_id']
            relation_type = arguments.get('relation_type', 'all')

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            logger.info(f"Buscando normas relacionadas con {law_id}, tipo: {relation_type}")

            # Obtener análisis de la norma para encontrar referencias
            response = await self.client.get_law_by_id(law_id, 'analisis')
            
            if not response.get('data'):
                return [TextContent(
                    type="text",
                    text=f"No se encontraron relaciones para la norma {law_id}"
                )]

            analysis_data = response['data']
            formatted_relations = self._format_law_relations(analysis_data, law_id, relation_type)

            return [TextContent(
                type="text",
                text=formatted_relations
            )]

        except APIError as e:
            logger.error(f"Error de API buscando relaciones de {law_id}: {e}")
            return [TextContent(
                type="text",
                text=f"Error accediendo a las relaciones: {e.mensaje}"
            )]
        except Exception as e:
            logger.error(f"Error inesperado buscando relaciones: {e}")
            return [TextContent(
                type="text",
                text=f"Error interno: {str(e)}"
            )]

    def _format_law_relations(self, analysis_data: Dict[str, Any], law_id: str, relation_type: str) -> str:
        """Formatea las relaciones de una norma."""
        output = []
        output.append(f"# 🔗 Normas relacionadas con `{law_id}`")
        output.append("")

        referencias = analysis_data.get('referencias', {})
        anteriores = referencias.get('anteriores', [])
        posteriores = referencias.get('posteriores', [])

        if not anteriores and not posteriores:
            return f"No se encontraron normas relacionadas con `{law_id}`."

        # Referencias anteriores (normas que esta norma afecta)
        if relation_type in ['all', 'modifies', 'derogates'] and anteriores:
            output.append("## 📖 Normas anteriores afectadas por esta norma")
            output.append("")
            
            for ref in anteriores:
                id_norma = ref.get('id_norma', 'N/A')
                relacion = ref.get('relacion', {})
                rel_text = relacion.get('texto', 'Relacionada') if isinstance(relacion, dict) else str(relacion)
                descripcion = ref.get('texto', 'Sin descripción')
                
                # Filtrar por tipo de relación si se especifica
                if relation_type == 'modifies' and 'MODIFICA' not in rel_text.upper():
                    continue
                if relation_type == 'derogates' and 'DEROGA' not in rel_text.upper():
                    continue
                
                output.append(f"- **{rel_text}:** `{id_norma}`")
                output.append(f"  - {descripcion}")
                output.append("")

        # Referencias posteriores (normas que afectan a esta norma)  
        if relation_type in ['all', 'modified_by', 'derogated_by'] and posteriores:
            output.append("## 📝 Normas posteriores que afectan a esta norma")
            output.append("")
            
            for ref in posteriores:
                id_norma = ref.get('id_norma', 'N/A')
                relacion = ref.get('relacion', {})
                rel_text = relacion.get('texto', 'Relacionada') if isinstance(relacion, dict) else str(relacion)
                descripcion = ref.get('texto', 'Sin descripción')
                
                # Filtrar por tipo de relación si se especifica
                if relation_type == 'modified_by' and 'MODIFICA' not in rel_text.upper():
                    continue
                if relation_type == 'derogated_by' and 'DEROGA' not in rel_text.upper():
                    continue
                
                output.append(f"- **{rel_text}:** `{id_norma}`")
                output.append(f"  - {descripcion}")
                output.append("")

        if len(output) <= 2:  # Solo el título
            return f"No se encontraron normas del tipo '{relation_type}' relacionadas con `{law_id}`."

        output.append("---")
        output.append("💡 Use `get_consolidated_law` con cualquiera de los IDs mostrados para obtener más información sobre esas normas.")

        return "\n".join(output)

    # =========================================================================
    # compare_law_versions
    # =========================================================================

    async def compare_law_versions(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """Compara el texto de una norma entre dos fechas de consolidación.

        Usa el historial de versiones de cada TextBlock para reconstruir el texto
        vigente en cada fecha y detectar diferencias.

        Args:
            arguments: Diccionario con law_id, from_date, to_date y granularity.

        Returns:
            TextContent con los cambios detectados en formato markdown.
        """
        try:
            law_id = arguments['law_id']
            from_date_raw = arguments['from_date']
            to_date_raw = arguments['to_date']
            granularity = arguments.get('granularity', 'articulo')
            max_changes = arguments.get('max_changes', DEFAULT_MAX_DIFF_CHANGES)

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            from_date = format_date_for_api(from_date_raw)
            to_date = format_date_for_api(to_date_raw)

            if from_date >= to_date:
                raise ValueError(f"from_date ({from_date}) debe ser anterior a to_date ({to_date})")

            logger.info(f"Comparando versiones de {law_id}: {from_date} → {to_date}, granularidad={granularity}")

            response = await self.client.get_law_by_id(law_id, 'texto')

            if not response.get('data'):
                return [TextContent(
                    type="text",
                    text=f"No se encontró texto para la norma {law_id}."
                )]

            bloques = response['data'].get('texto', [])
            if not isinstance(bloques, list):
                bloques = [bloques] if bloques else []

            changes = self._detect_version_changes(bloques, from_date, to_date, granularity)
            formatted = self._format_version_comparison(
                changes, law_id, from_date_raw, to_date_raw, max_changes=max_changes
            )
            return [TextContent(type="text", text=formatted)]

        except APIError as e:
            logger.error(f"Error de API comparando versiones de {law_id}: {e}")
            return [TextContent(type="text", text=f"Error accediendo a la norma {law_id}: {e.mensaje}")]
        except Exception as e:
            logger.error(f"Error inesperado comparando versiones: {e}")
            return [TextContent(type="text", text=f"Error interno: {str(e)}")]

    def _get_active_version(self, versiones: List[Dict[str, Any]], target_date: str) -> Optional[Dict[str, Any]]:
        """Devuelve la versión activa de un bloque en una fecha dada.

        La versión activa es la de mayor fecha_vigencia que sea <= target_date.
        """
        candidates = []
        for v in versiones:
            fv = v.get('fecha_vigencia') or v.get('fecha_publicacion', '')
            if fv and fv <= target_date:
                candidates.append((fv, v))
        if not candidates:
            return None
        # La más reciente que no supera target_date
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    def _detect_version_changes(
        self,
        bloques: List[Dict[str, Any]],
        from_date: str,
        to_date: str,
        granularity: str
    ) -> List[Dict[str, Any]]:
        """Detecta cambios en los bloques entre dos fechas."""
        changes = []

        for bloque in bloques:
            tipo = bloque.get('tipo', '')
            block_id = bloque.get('id', 'N/A')
            titulo = bloque.get('titulo', 'Sin título')

            # Filtrar según granularidad
            if granularity == 'articulo' and tipo not in _ARTICLE_TIPOS:
                continue

            versiones = bloque.get('versiones', [])
            if not isinstance(versiones, list):
                versiones = [versiones] if versiones else []

            v_from = self._get_active_version(versiones, from_date)
            v_to = self._get_active_version(versiones, to_date)

            old_text = self._clean_html_content(v_from.get('contenido_html', '')) if v_from else None
            new_text = self._clean_html_content(v_to.get('contenido_html', '')) if v_to else None

            if v_from is None and v_to is not None:
                changes.append({
                    'unit_type': tipo,
                    'unit_id': block_id,
                    'unit_title': titulo,
                    'change_type': 'added',
                    'old_text': None,
                    'new_text': new_text,
                })
            elif v_from is not None and v_to is None:
                changes.append({
                    'unit_type': tipo,
                    'unit_id': block_id,
                    'unit_title': titulo,
                    'change_type': 'removed',
                    'old_text': old_text,
                    'new_text': None,
                })
            elif v_from and v_to:
                old_html = v_from.get('contenido_html', '')
                new_html = v_to.get('contenido_html', '')
                # Detectar cambio real: comparar norma modificadora o contenido
                id_from = v_from.get('id_norma', '')
                id_to = v_to.get('id_norma', '')
                if id_from != id_to or old_html != new_html:
                    changes.append({
                        'unit_type': tipo,
                        'unit_id': block_id,
                        'unit_title': titulo,
                        'change_type': 'modified',
                        'old_text': old_text,
                        'new_text': new_text,
                    })

        return changes

    def _format_version_comparison(
        self,
        changes: List[Dict[str, Any]],
        law_id: str,
        from_date: str,
        to_date: str,
        max_changes: int = DEFAULT_MAX_DIFF_CHANGES,
    ) -> str:
        """Formatea el resultado de la comparación de versiones acotando el tamaño total."""
        output = [
            f"# 🔄 Comparación de versiones: `{law_id}`",
            f"**Desde:** {from_date} → **Hasta:** {to_date}",
            "",
        ]

        if not changes:
            output.append("✅ **Sin cambios detectados** entre las dos fechas para los bloques analizados.")
            output.append("")
            output.append(
                "Nota: esto puede ocurrir si la norma no fue modificada entre esas fechas, "
                "o si ninguna versión con esas fechas de vigencia está disponible en el BOE."
            )
            return "\n".join(output)

        added = [c for c in changes if c['change_type'] == 'added']
        modified = [c for c in changes if c['change_type'] == 'modified']
        removed = [c for c in changes if c['change_type'] == 'removed']

        output.append(
            f"**Resumen:** {len(added)} añadidos · {len(modified)} modificados · {len(removed)} eliminados"
        )
        output.append("")

        detailed_count = 0
        current_chars = sum(len(line) for line in output)
        omitted: List[Dict[str, Any]] = []

        def _can_render_detail(section_lines: List[str]) -> bool:
            nonlocal detailed_count, current_chars
            if detailed_count >= max_changes:
                return False
            section_len = sum(len(line) + 1 for line in section_lines)
            if detailed_count > 0 and current_chars + section_len > MAX_DIFF_OUTPUT_CHARS:
                return False
            detailed_count += 1
            current_chars += section_len
            return True

        if added:
            added_rendered: List[str] = []
            for c in added:
                lines = [f"### `{c['unit_id']}` — {c['unit_title'] or c['unit_id']}"]
                if c['new_text']:
                    snippet = c['new_text'][:300] + ('…' if len(c['new_text']) > 300 else '')
                    lines.append(f"> {snippet}")
                lines.append("")
                if _can_render_detail(lines):
                    added_rendered.extend(lines)
                else:
                    omitted.append(c)
            if added_rendered:
                output.append("## ✅ Bloques añadidos")
                output.extend(added_rendered)

        if modified:
            mod_rendered: List[str] = []
            for c in modified:
                lines = [f"### `{c['unit_id']}` — {c['unit_title'] or c['unit_id']}"]
                diff_block = generate_unified_diff(
                    c.get('old_text'),
                    c.get('new_text'),
                    from_label=f"Versión {from_date}",
                    to_label=f"Versión {to_date}",
                )
                if diff_block:
                    lines.append(diff_block)
                else:
                    lines.append("*(Cambio de metadatos o norma modificadora sin variación textual visible)*")
                lines.append("")
                if _can_render_detail(lines):
                    mod_rendered.extend(lines)
                else:
                    omitted.append(c)
            if mod_rendered:
                output.append("## ✏️ Bloques modificados")
                output.extend(mod_rendered)

        if removed:
            rem_rendered: List[str] = []
            for c in removed:
                lines = [f"### `{c['unit_id']}` — {c['unit_title'] or c['unit_id']}"]
                if c['old_text']:
                    snippet = c['old_text'][:300] + ('…' if len(c['old_text']) > 300 else '')
                    lines.append(f"> {snippet}")
                lines.append("")
                if _can_render_detail(lines):
                    rem_rendered.extend(lines)
                else:
                    omitted.append(c)
            if rem_rendered:
                output.append("## ❌ Bloques eliminados")
                output.extend(rem_rendered)

        if omitted:
            output.append(f"## 📋 Otros {len(omitted)} bloque(s) con cambios (resumen)")
            compact_ids = ", ".join(f"`{c['unit_id']}`" for c in omitted[:80])
            if len(omitted) > 80:
                compact_ids += f", … (+{len(omitted) - 80} más)"
            output.append(compact_ids)
            output.append("")

        output.append("---")
        output.append(
            "💡 Usa `get_law_text_block` con cualquiera de los IDs anteriores (y opcionalmente `date`) "
            "para leer la redacción completa en cada fecha."
        )
        return "\n".join(output)

    # =========================================================================
    # search_law_articles
    # =========================================================================

    async def search_law_articles(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """Busca artículos dentro de una norma que contengan un texto dado.

        Args:
            arguments: Diccionario con law_id, query, search_in y limit.

        Returns:
            TextContent con los artículos que coinciden y sus fragmentos relevantes.
        """
        try:
            law_id = arguments['law_id']
            query = arguments['query']
            search_in = arguments.get('search_in', 'ambos')
            limit = arguments.get('limit', 20)

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")
            if not query.strip():
                raise ValueError("El parámetro 'query' no puede estar vacío.")

            logger.info(f"Buscando '{query}' en artículos de {law_id}, search_in={search_in}")

            response = await self.client.get_law_by_id(law_id, 'texto')

            if not response.get('data'):
                return [TextContent(type="text", text=f"No se encontró texto para la norma {law_id}.")]

            bloques = response['data'].get('texto', [])
            if not isinstance(bloques, list):
                bloques = [bloques] if bloques else []

            matches = self._search_in_blocks(bloques, query, search_in, limit)
            formatted = self._format_article_search(matches, law_id, query)
            return [TextContent(type="text", text=formatted)]

        except APIError as e:
            logger.error(f"Error de API buscando en artículos de {law_id}: {e}")
            return [TextContent(type="text", text=f"Error accediendo a la norma {law_id}: {e.mensaje}")]
        except Exception as e:
            logger.error(f"Error inesperado buscando artículos: {e}")
            return [TextContent(type="text", text=f"Error interno: {str(e)}")]

    def _search_in_blocks(
        self,
        bloques: List[Dict[str, Any]],
        query: str,
        search_in: str,
        limit: int
    ) -> List[Dict[str, Any]]:
        """Busca el query en los bloques de tipo precepto."""
        query_lower = query.lower()
        matches = []

        for bloque in bloques:
            if bloque.get('tipo') not in _ARTICLE_TIPOS:
                continue

            block_id = bloque.get('id', 'N/A')
            titulo = bloque.get('titulo', '')

            versiones = bloque.get('versiones', [])
            if not isinstance(versiones, list):
                versiones = [versiones] if versiones else []

            html = versiones[0].get('contenido_html', '') if versiones else ''
            plain_text = self._clean_html_content(html)

            found_in_title = (search_in in ('titulo', 'ambos')) and query_lower in titulo.lower()
            found_in_text = (search_in in ('texto', 'ambos')) and query_lower in plain_text.lower()

            if not (found_in_title or found_in_text):
                continue

            # Construir snippet con contexto
            snippet = self._build_snippet(plain_text, query_lower)

            matches.append({
                'article_id': block_id,
                'title': titulo,
                'snippet': snippet,
                'full_text': plain_text if len(plain_text) <= 500 else None,
            })

            if len(matches) >= limit:
                break

        return matches

    def _build_snippet(self, text: str, query_lower: str, context: int = 100) -> str:
        """Construye un fragmento de texto alrededor de la primera coincidencia."""
        pos = text.lower().find(query_lower)
        if pos < 0:
            return text[:200] + ('…' if len(text) > 200 else '')

        start = max(0, pos - context)
        end = min(len(text), pos + len(query_lower) + context)
        snippet = text[start:end]
        if start > 0:
            snippet = '…' + snippet
        if end < len(text):
            snippet += '…'
        return snippet

    def _format_article_search(
        self,
        matches: List[Dict[str, Any]],
        law_id: str,
        query: str
    ) -> str:
        """Formatea los resultados de búsqueda de artículos."""
        output = [
            f"# 🔍 Búsqueda en artículos de `{law_id}`",
            f"**Query:** «{query}»",
            "",
        ]

        if not matches:
            output.append(f"No se encontraron artículos que contengan «{query}» en esta norma.")
            return "\n".join(output)

        output.append(f"**{len(matches)} artículo(s) encontrado(s):**")
        output.append("")

        for m in matches:
            output.append(f"### `{m['article_id']}` — {m['title']}")
            output.append(f"> {m['snippet']}")
            output.append("")

        output.append("---")
        output.append("💡 Usa `get_law_text_block` con cualquiera de los IDs para leer el artículo completo.")
        return "\n".join(output)

    # =========================================================================
    # get_law_metadata
    # =========================================================================

    async def get_law_metadata(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """Obtiene únicamente los metadatos de una norma, sin cargar el texto.

        Args:
            arguments: Diccionario con law_id.

        Returns:
            TextContent con los metadatos estructurados.
        """
        try:
            law_id = arguments['law_id']

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            logger.info(f"Obteniendo metadatos de norma {law_id}")

            response = await self.client.get_law_by_id(law_id, 'metadatos')

            if not response.get('data'):
                return [TextContent(type="text", text=f"No se encontraron metadatos para la norma {law_id}.")]

            formatted = self._format_law_metadata(response['data'])
            return [TextContent(type="text", text=formatted)]

        except APIError as e:
            if e.codigo == 404:
                fallback = await self._try_diario_fallback(law_id, include_full_text=False)
                if fallback:
                    return [TextContent(type="text", text=fallback)]
            logger.error(f"Error de API obteniendo metadatos de {law_id}: {e}")
            return [TextContent(type="text", text=f"Error accediendo a la norma {law_id}: {e.mensaje}")]
        except Exception as e:
            logger.error(f"Error inesperado obteniendo metadatos: {e}")
            return [TextContent(type="text", text=f"Error interno: {str(e)}")]

    async def _try_diario_fallback(
        self, law_id: str, include_full_text: bool = False
    ) -> Optional[str]:
        """Fallback automático al XML del Diario BOE cuando una norma da 404 en Legislación Consolidada."""
        getter = getattr(self.client, "get_diario_document_xml", None)
        if getter is None:
            return None
        try:
            diario_resp = await getter(law_id)
        except Exception:
            return None

        data = diario_resp.get("data") if isinstance(diario_resp, dict) else None
        if not isinstance(data, dict) or not data.get("metadatos"):
            return None

        meta = data["metadatos"]
        output = [
            f"# 📜 {meta.get('titulo') or law_id}",
            "",
            "> ℹ️ **Documento del Diario del BOE (no consolidado):** esta disposición no figura en el "
            "índice de *Legislación Consolidada* del BOE, por lo que sus metadatos se han recuperado "
            "directamente de la publicación oficial del Diario del BOE (`xml.php`).",
            "",
            "## Información básica",
            f"- **Identificador BOE:** `{meta.get('identificador', law_id)}`",
        ]
        if meta.get("fecha_publicacion"):
            output.append(
                f"- **Fecha de publicación:** {format_date_spanish(meta['fecha_publicacion'])}"
            )
        if meta.get("fecha_disposicion"):
            output.append(
                f"- **Fecha de disposición:** {format_date_spanish(meta['fecha_disposicion'])}"
            )
        if meta.get("numero_oficial"):
            output.append(f"- **Número oficial:** {meta['numero_oficial']}")
        if meta.get("departamento"):
            output.append(f"- **Departamento:** {meta['departamento']}")
        if meta.get("rango"):
            output.append(f"- **Rango normativo:** {meta['rango']}")
        if meta.get("diario_numero"):
            sec = f" · Sección {meta['seccion']}" if meta.get("seccion") else ""
            pags = (
                f" · págs. {meta['pagina_inicial']}-{meta['pagina_final']}"
                if meta.get("pagina_inicial") and meta.get("pagina_final")
                else ""
            )
            output.append(f"- **Diario:** {meta.get('diario', 'BOE')} núm. {meta['diario_numero']}{sec}{pags}")

        output.append("")
        output.append("## Enlaces oficiales")
        if meta.get("url_html"):
            output.append(f"- **Publicación oficial (HTML):** {meta['url_html']}")
        if meta.get("url_pdf"):
            output.append(f"- **Publicación oficial (PDF):** {meta['url_pdf']}")
        if meta.get("url_xml"):
            output.append(f"- **Publicación oficial (XML):** {meta['url_xml']}")

        texto_html = data.get("texto_html", "")
        if include_full_text and texto_html:
            output.append("")
            output.append("## 📄 Texto oficial")
            output.append("")
            output.append(self._clean_html_content(texto_html))
        else:
            output.append("")
            output.append(
                f"💡 Usa `read_boe_document` con `source: \"{law_id}\"` para leer el texto completo de esta disposición."
            )

        return "\n".join(output)

    # =========================================================================
    # list_related_laws
    # =========================================================================

    async def list_related_laws(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """Lista normas relacionadas con control granular sobre los tipos de relación.

        A diferencia de find_related_laws (que filtra por tipo único), esta tool
        acepta flags booleanos para cada categoría de relación.

        Args:
            arguments: Diccionario con law_id y flags include_*.

        Returns:
            TextContent con las relaciones agrupadas por categoría.
        """
        try:
            law_id = arguments['law_id']
            include_derogating = arguments.get('include_derogating', True)
            include_development = arguments.get('include_development', True)
            include_references = arguments.get('include_references', True)

            if not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador de norma inválido: {law_id}")

            logger.info(
                f"Listando normas relacionadas con {law_id}: "
                f"derogating={include_derogating}, development={include_development}, "
                f"references={include_references}"
            )

            response = await self.client.get_law_by_id(law_id, 'analisis')

            if not response.get('data'):
                return [TextContent(type="text", text=f"No se encontró análisis para la norma {law_id}.")]

            analysis_data = response['data']
            formatted = self._format_related_laws(
                analysis_data, law_id,
                include_derogating, include_development, include_references
            )
            return [TextContent(type="text", text=formatted)]

        except APIError as e:
            logger.error(f"Error de API listando relaciones de {law_id}: {e}")
            return [TextContent(type="text", text=f"Error accediendo a la norma {law_id}: {e.mensaje}")]
        except Exception as e:
            logger.error(f"Error inesperado listando relaciones: {e}")
            return [TextContent(type="text", text=f"Error interno: {str(e)}")]

    def _classify_relation(self, rel_text: str) -> str:
        """Clasifica una relación en derogating, development o reference."""
        upper = rel_text.upper()
        if any(kw in upper for kw in ('DEROGA', 'ANULA', 'SUPRIME')):
            return 'derogating'
        if any(kw in upper for kw in ('DESARROLLA', 'COMPLEMENTA', 'EJECUTA', 'APLICA')):
            return 'development'
        return 'reference'

    def _format_related_laws(
        self,
        analysis_data: Dict[str, Any],
        law_id: str,
        include_derogating: bool,
        include_development: bool,
        include_references: bool
    ) -> str:
        """Formatea las relaciones de la norma agrupadas por categoría."""
        output = [f"# 🔗 Normas relacionadas con `{law_id}`", ""]

        referencias = analysis_data.get('referencias', {})
        anteriores = referencias.get('anteriores', [])
        posteriores = referencias.get('posteriores', [])

        all_refs = [
            {'dir': 'anterior', **ref} for ref in anteriores
        ] + [
            {'dir': 'posterior', **ref} for ref in posteriores
        ]

        if not all_refs:
            output.append(f"No se encontraron normas relacionadas con `{law_id}`.")
            return "\n".join(output)

        # Clasificar
        groups: Dict[str, List[Dict]] = {'derogating': [], 'development': [], 'reference': []}
        for ref in all_refs:
            relacion = ref.get('relacion', {})
            rel_text = relacion.get('texto', '') if isinstance(relacion, dict) else str(relacion)
            cat = self._classify_relation(rel_text)
            groups[cat].append(ref)

        total_shown = 0

        def _render_group(label: str, refs: List[Dict]) -> None:
            nonlocal total_shown
            if not refs:
                return
            output.append(f"## {label} ({len(refs)})")
            output.append("")
            for ref in refs:
                id_norma = ref.get('id_norma', 'N/A')
                relacion = ref.get('relacion', {})
                rel_text = relacion.get('texto', 'Relacionada') if isinstance(relacion, dict) else str(relacion)
                desc = ref.get('texto', '')
                dir_arrow = "← afecta a esta norma" if ref.get('dir') == 'posterior' else "→ afecta a norma anterior"
                output.append(f"- **`{id_norma}`** — {rel_text}")
                if desc:
                    output.append(f"  - {desc}")
                output.append(f"  - *{dir_arrow}*")
                output.append("")
                total_shown += 1

        if include_derogating:
            _render_group("🚫 Derogación / Anulación", groups['derogating'])
        if include_development:
            _render_group("📋 Desarrollo reglamentario", groups['development'])
        if include_references:
            _render_group("🔗 Otras referencias", groups['reference'])

        if total_shown == 0:
            output.append("No se encontraron relaciones para los filtros seleccionados.")
        else:
            output.append("---")
            output.append(
                f"**Total:** {total_shown} relación(es) mostrada(s). "
                "Usa `get_consolidated_law` con cualquier ID para obtener más detalles."
            )

        return "\n".join(output)