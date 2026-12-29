"""
Servidor principal del MCP para el BOE.

Este módulo implementa el servidor MCP que coordina todas las herramientas
y maneja la comunicación con Claude.
"""

import asyncio
import logging
import sys
from typing import Any, Sequence

from pydantic import AnyUrl

from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions
import mcp.server.stdio
import mcp.types as types

from .utils.http_client import BOEHTTPClient
from .tools.legislation import LegislationTools
from .tools.summaries import SummaryTools
from .tools.auxiliary import AuxiliaryTools
from .tools.documents import DocumentTools
from .tools.analysis import AnalysisTools

# Configurar logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class BOEMCPServer:
    """Servidor MCP principal para el BOE."""
    
    def __init__(self):
        """Inicializa el servidor MCP."""
        self.server = Server("mcp-boe")
        self.http_client = None
        self.legislation_tools = None
        self.summary_tools = None
        self.auxiliary_tools = None
        self.analysis_tools = None
        self.document_tools = DocumentTools()
        self._setup_handlers()

    def _setup_handlers(self):
        """Configura los handlers del servidor MCP."""
        
        @self.server.list_tools()
        async def handle_list_tools() -> list[types.Tool]:
            """Lista todas las herramientas disponibles."""
            tools = []
            
            if self.legislation_tools:
                tools.extend(self.legislation_tools.get_tools())
            
            if self.summary_tools:
                tools.extend(self.summary_tools.get_tools())
            
            if self.auxiliary_tools:
                tools.extend(self.auxiliary_tools.get_tools())

            if self.analysis_tools:
                tools.extend(self.analysis_tools.get_tools())

            tools.extend(self.document_tools.get_tools())

            logger.info(f"Listando {len(tools)} herramientas disponibles")
            return tools

        @self.server.call_tool()
        async def handle_call_tool(
            name: str, arguments: dict[str, Any] | None
        ) -> list[types.TextContent | types.ImageContent | types.EmbeddedResource]:
            """Maneja la llamada a una herramienta específica."""
            if arguments is None:
                arguments = {}

            logger.info(f"Llamando herramienta: {name} con argumentos: {arguments}")

            # Tabla de despacho: evita una cadena larga de if/elif
            dispatch: dict[str, Any] = {
                # Legislación
                "search_consolidated_legislation": lambda a: self.legislation_tools.search_consolidated_legislation(a),
                "get_consolidated_law":            lambda a: self.legislation_tools.get_consolidated_law(a),
                "get_law_text_block":              lambda a: self.legislation_tools.get_law_text_block(a),
                "get_law_structure":               lambda a: self.legislation_tools.get_law_structure(a),
                "find_related_laws":               lambda a: self.legislation_tools.find_related_laws(a),
                # Sumarios
                "get_boe_summary":                 lambda a: self.summary_tools.get_boe_summary(a),
                "get_borme_summary":               lambda a: self.summary_tools.get_borme_summary(a),
                "search_recent_boe":               lambda a: self.summary_tools.search_recent_boe(a),
                "get_weekly_summary":              lambda a: self.summary_tools.get_weekly_summary(a),
                # Tablas auxiliares
                "get_departments_table":           lambda a: self.auxiliary_tools.get_departments_table(a),
                "get_legal_ranges_table":          lambda a: self.auxiliary_tools.get_legal_ranges_table(a),
                "get_matters_table":               lambda a: self.auxiliary_tools.get_matters_table(a),
                "get_scopes_table":                lambda a: self.auxiliary_tools.get_scopes_table(a),
                "get_consolidation_states_table":  lambda a: self.auxiliary_tools.get_consolidation_states_table(a),
                "search_auxiliary_data":           lambda a: self.auxiliary_tools.search_auxiliary_data(a),
                "get_code_description":            lambda a: self.auxiliary_tools.get_code_description(a),
                # Legislación avanzada (grupo A)
                "compare_law_versions":            lambda a: self.legislation_tools.compare_law_versions(a),
                "search_law_articles":             lambda a: self.legislation_tools.search_law_articles(a),
                "get_law_metadata":                lambda a: self.legislation_tools.get_law_metadata(a),
                "list_related_laws":               lambda a: self.legislation_tools.list_related_laws(a),
                # Sumarios avanzados (grupo B)
                "get_boe_summary_range":           lambda a: self.summary_tools.get_boe_summary_range(a),
                "watch_boe_changes":               lambda a: self.summary_tools.watch_boe_changes(a),
                "group_summary_by_department":     lambda a: self.summary_tools.group_summary_by_department(a),
                # Tablas auxiliares avanzadas (grupo C)
                "search_departments_advanced":     lambda a: self.auxiliary_tools.search_departments_advanced(a),
                "list_topics_for_law":             lambda a: self.auxiliary_tools.list_topics_for_law(a),
                "suggest_auxiliary_filters":       lambda a: self.auxiliary_tools.suggest_auxiliary_filters(a),
                # Calidad de vida (grupo D)
                "summarize_law_sections":          lambda a: self.analysis_tools.summarize_law_sections(a),
                "paginate_law_text":               lambda a: self.analysis_tools.paginate_law_text(a),
                "explain_law_structure":           lambda a: self.analysis_tools.explain_law_structure(a),
                "normalize_boe_reference":         lambda a: self.analysis_tools.normalize_boe_reference(a),
                # Documentos (PDF y XML)
                "read_boe_pdf":                    lambda a: self.document_tools.read_boe_pdf(a),
                "read_boe_document":               lambda a: self.document_tools.read_boe_document(a),
            }

            handler = dispatch.get(name)
            if handler is None:
                raise ValueError(f"Herramienta desconocida: {name}")

            try:
                return await handler(arguments)
            except Exception as e:
                logger.error(f"Error ejecutando herramienta {name}: {e}")
                return [
                    types.TextContent(
                        type="text",
                        text=f"Error ejecutando {name}: {str(e)}"
                    )
                ]

        @self.server.list_prompts()
        async def handle_list_prompts() -> list[types.Prompt]:
            """Lista los prompts disponibles."""
            return [
                types.Prompt(
                    name="buscar_legislacion",
                    description="Busca y resume una norma o conjunto de normas del BOE",
                    arguments=[
                        types.PromptArgument(name="tema", description="Tema o nombre de la norma a buscar", required=True),
                        types.PromptArgument(name="departamento", description="Ministerio u organismo emisor (opcional)", required=False),
                    ],
                ),
                types.Prompt(
                    name="analizar_norma",
                    description="Analiza en profundidad una norma específica: metadatos, estado, referencias y estructura",
                    arguments=[
                        types.PromptArgument(name="id_norma", description="Identificador BOE (ej: BOE-A-2015-10566)", required=True),
                    ],
                ),
                types.Prompt(
                    name="resumen_boe_dia",
                    description="Obtiene y resume las publicaciones más relevantes del BOE de una fecha concreta",
                    arguments=[
                        types.PromptArgument(name="fecha", description="Fecha en formato AAAAMMDD (ej: 20240529)", required=True),
                        types.PromptArgument(name="seccion", description="Sección del BOE (1, 2A, 2B, 3, 4, 5) — opcional", required=False),
                    ],
                ),
                types.Prompt(
                    name="comparar_normas",
                    description="Compara dos normas: busca relaciones de modificación o derogación entre ellas",
                    arguments=[
                        types.PromptArgument(name="id_norma_1", description="Identificador de la primera norma", required=True),
                        types.PromptArgument(name="id_norma_2", description="Identificador de la segunda norma", required=True),
                    ],
                ),
            ]

        @self.server.get_prompt()
        async def handle_get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
            """Devuelve el contenido de un prompt específico."""
            args = arguments or {}

            if name == "buscar_legislacion":
                tema = args.get("tema", "")
                departamento = args.get("departamento", "")
                dept_hint = f" emitida por {departamento}" if departamento else ""
                return types.GetPromptResult(
                    description=f"Buscar legislación sobre: {tema}",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(
                                type="text",
                                text=(
                                    f"Busca en la legislación consolidada del BOE información sobre '{tema}'{dept_hint}.\n\n"
                                    "Por favor:\n"
                                    "1. Usa `search_consolidated_legislation` para encontrar las normas relevantes.\n"
                                    "2. Para las 2-3 más relevantes, usa `get_consolidated_law` para obtener sus metadatos y análisis.\n"
                                    "3. Presenta un resumen claro con: título, identificador BOE-A, fecha de publicación, estado de vigencia y enlace oficial al BOE.\n"
                                    "4. Indica si alguna norma ha sido modificada o derogada (y con qué fecha o salvedades).\n"
                                    "5. No inventes artículos, plazos ni requisitos que no figuren literalmente en el texto recuperado.\n"
                                    "6. Advierte que el texto consolidado del BOE es meramente informativo y carece de valor jurídico oficial."
                                ),
                            ),
                        )
                    ],
                )

            elif name == "analizar_norma":
                id_norma = args.get("id_norma", "")
                return types.GetPromptResult(
                    description=f"Análisis completo de {id_norma}",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(
                                type="text",
                                text=(
                                    f"Analiza en profundidad la norma `{id_norma}` del BOE.\n\n"
                                    "Sigue estos pasos:\n"
                                    "1. Usa `get_consolidated_law` con `include_metadata=true` e `include_analysis=true`.\n"
                                    "2. Usa `get_law_structure` para mostrar el índice de la norma.\n"
                                    "3. Usa `find_related_laws` para identificar normas que la modifican o derogan.\n"
                                    "4. Presenta un informe estructurado con: datos básicos, estado actual, "
                                    "materias que regula, historial de modificaciones y estructura.\n"
                                    "5. Señala si la consolidación está actualizada o si hay cambios pendientes.\n"
                                    "6. Cita siempre el identificador BOE-A, bloque exacto y enlace oficial, sin inventar plazos ni contenido ausente, e incluye la advertencia de que el texto consolidado es meramente informativo y debe contrastarse con la publicación oficial del BOE."
                                ),
                            ),
                        )
                    ],
                )

            elif name == "resumen_boe_dia":
                fecha = args.get("fecha", "")
                seccion = args.get("seccion", "")
                seccion_hint = f" de la sección {seccion}" if seccion else ""
                return types.GetPromptResult(
                    description=f"Resumen del BOE del {fecha}",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(
                                type="text",
                                text=(
                                    f"Obtén y resume las publicaciones del BOE del día {fecha}{seccion_hint}.\n\n"
                                    "Por favor:\n"
                                    "1. Usa `get_boe_summary` para obtener el sumario completo.\n"
                                    "2. Identifica las disposiciones más relevantes (especialmente de la Sección I).\n"
                                    "3. Agrupa los documentos por departamento emisor.\n"
                                    "4. Destaca leyes, reales decretos y resoluciones de especial importancia.\n"
                                    "5. Proporciona los enlaces PDF de los documentos más destacados."
                                ),
                            ),
                        )
                    ],
                )

            elif name == "comparar_normas":
                id1 = args.get("id_norma_1", "")
                id2 = args.get("id_norma_2", "")
                return types.GetPromptResult(
                    description=f"Comparar {id1} y {id2}",
                    messages=[
                        types.PromptMessage(
                            role="user",
                            content=types.TextContent(
                                type="text",
                                text=(
                                    f"Compara las normas `{id1}` y `{id2}` del BOE.\n\n"
                                    "Sigue estos pasos:\n"
                                    f"1. Usa `get_consolidated_law` para obtener los metadatos de `{id1}`.\n"
                                    f"2. Usa `get_consolidated_law` para obtener los metadatos de `{id2}`.\n"
                                    f"3. Usa `find_related_laws` en cada una para ver si existe relación directa entre ellas.\n"
                                    "4. Elabora una tabla comparativa con: rango normativo, fecha, departamento, estado de vigencia.\n"
                                    "5. Explica si una modifica, complementa o deroga a la otra (incluyendo fecha de efectos y excepciones o disposiciones transitorias), sin inventar contenido ausente y recordando que el texto consolidado del BOE es meramente informativo."
                                ),
                            ),
                        )
                    ],
                )

            else:
                raise ValueError(f"Prompt desconocido: {name}")

        @self.server.list_resources()
        async def handle_list_resources() -> list[types.Resource]:
            """Lista los recursos disponibles."""
            return [
                types.Resource(
                    uri=AnyUrl("boe://help"),
                    name="Ayuda del MCP BOE",
                    description="Guía de uso de las herramientas del BOE",
                    mimeType="text/markdown",
                ),
                types.Resource(
                    uri=AnyUrl("boe://status"),
                    name="Estado del servicio",
                    description="Estado actual de la conectividad con la API del BOE",
                    mimeType="text/plain",
                ),
                types.Resource(
                    uri=AnyUrl("boe://legal-guide"),
                    name="Guía de uso jurídico y advertencias del BOE",
                    description="Formato de cita recomendado, ejemplos verificados y advertencia sobre texto consolidado informativo",
                    mimeType="text/markdown",
                ),
            ]

        @self.server.list_resource_templates()
        async def handle_list_resource_templates() -> list[types.ResourceTemplate]:
            """Lista las plantillas de recursos dinámicos disponibles."""
            return [
                types.ResourceTemplate(
                    uriTemplate="boe://law/{law_id}",
                    name="Norma consolidada del BOE",
                    description="Metadatos y análisis jurídico de una norma por su ID (ej: BOE-A-2015-10566)",
                    mimeType="text/markdown",
                ),
                types.ResourceTemplate(
                    uriTemplate="boe://law/{law_id}/block/{block_id}",
                    name="Bloque de texto de una norma",
                    description="Texto vigente de un artículo o disposición concreta (ej: boe://law/BOE-A-2015-10566/block/a1)",
                    mimeType="text/markdown",
                ),
                types.ResourceTemplate(
                    uriTemplate="boe://summary/{date}",
                    name="Sumario diario del BOE",
                    description="Sumario del BOE para una fecha AAAAMMDD (ej: boe://summary/20240529)",
                    mimeType="text/markdown",
                ),
                types.ResourceTemplate(
                    uriTemplate="boe://tables/{table_name}",
                    name="Tabla auxiliar del BOE",
                    description="Tabla oficial de códigos: departamentos, rangos, materias, ambitos o estados-consolidacion",
                    mimeType="text/markdown",
                ),
            ]

        @self.server.read_resource()
        async def handle_read_resource(uri: Any) -> str:
            """Lee un recurso estático o dinámico específico."""
            return await self._read_resource_content(str(uri))

    async def _read_resource_content(self, uri: str) -> str:
        """Resuelve un URI de recurso estático o dinámico."""
        if uri == "boe://help":
            return self._get_help_content()
        if uri == "boe://status":
            return await self._get_status_content()
        if uri == "boe://legal-guide":
            return self._get_legal_guide_content()

        # Plantillas dinámicas
        if uri.startswith("boe://law/"):
            rest = uri.removeprefix("boe://law/").strip("/")
            if "/block/" in rest:
                law_id, block_id = rest.split("/block/", 1)
                if not self.legislation_tools:
                    raise ValueError("Servidor no inicializado")
                res = await self.legislation_tools.get_law_text_block(
                    {"law_id": law_id, "block_id": block_id}
                )
                return res[0].text if res else ""
            if not self.legislation_tools:
                raise ValueError("Servidor no inicializado")
            res = await self.legislation_tools.get_consolidated_law(
                {"law_id": rest, "include_metadata": True, "include_analysis": True}
            )
            return res[0].text if res else ""

        if uri.startswith("boe://summary/"):
            date = uri.removeprefix("boe://summary/").strip("/")
            if not self.summary_tools:
                raise ValueError("Servidor no inicializado")
            res = await self.summary_tools.get_boe_summary({"date": date})
            return res[0].text if res else ""

        if uri.startswith("boe://tables/"):
            table_name = uri.removeprefix("boe://tables/").strip("/")
            if not self.auxiliary_tools:
                raise ValueError("Servidor no inicializado")
            table_dispatch = {
                "departamentos": self.auxiliary_tools.get_departments_table,
                "rangos": self.auxiliary_tools.get_legal_ranges_table,
                "materias": self.auxiliary_tools.get_matters_table,
                "ambitos": self.auxiliary_tools.get_scopes_table,
                "estados-consolidacion": self.auxiliary_tools.get_consolidation_states_table,
            }
            fn = table_dispatch.get(table_name)
            if fn is None:
                raise ValueError(
                    f"Tabla auxiliar desconocida: {table_name}. "
                    f"Válidas: {', '.join(table_dispatch)}"
                )
            res = await fn({})
            return res[0].text if res else ""

        raise ValueError(f"Recurso desconocido: {uri}")

    def _get_help_content(self) -> str:
        """Genera el contenido de ayuda actualizado con las 32 herramientas y recursos."""
        return """# 📖 Guía del MCP BOE

## 🔍 Herramientas de Legislación Consolidada (9)

- `search_consolidated_legislation` — Busca normas con escalado automático (título exacto → palabras en título → texto completo) y filtros por departamento, rango, materia y fechas.
- `get_consolidated_law` — Metadatos, análisis jurídico, ELI y texto consolidado de una norma.
- `get_law_metadata` — Solo metadatos rápidos sin cargar texto.
- `get_law_text_block` — Obtiene un artículo o disposición concreta; admite `date` (AAAAMMDD / YYYY-MM-DD) para consulta histórica *point-in-time*.
- `get_law_structure` — Índice completo de bloques de una norma.
- `find_related_laws` — Normas que modifican o derogan una ley (filtro por tipo único).
- `list_related_laws` — Normas relacionadas con control granular (`include_derogating`, `include_development`, `include_references`).
- `compare_law_versions` — Compara versiones entre dos fechas con diff unificado por artículo.
- `search_law_articles` — Busca texto dentro de los artículos vigentes de una norma.

## 📰 Herramientas de Sumarios BOE / BORME (7)

- `get_boe_summary` — Sumario del BOE para una fecha (`date: "AAAAMMDD"`).
- `get_borme_summary` — Sumario del BORME (Registro Mercantil).
- `search_recent_boe` — Busca documentos en el BOE de los últimos días (descarga paralela).
- `get_weekly_summary` — Estadísticas y resumen semanal del BOE.
- `get_boe_summary_range` — Agrega sumarios de un rango de fechas (máx. 31 días).
- `watch_boe_changes` — Radar normativo por palabras clave y secciones (`sections: "1,3"`).
- `group_summary_by_department` — Agrupa publicaciones de un rango por departamento emisor.

## 🏛️ Herramientas de Tablas Auxiliares (10)

- `get_departments_table`, `get_legal_ranges_table`, `get_matters_table`, `get_scopes_table`, `get_consolidation_states_table`
- `search_auxiliary_data` — Búsqueda en todas las tablas auxiliares.
- `get_code_description` — Descripción de un código concreto.
- `search_departments_advanced` — Búsqueda avanzada con filtro jerárquico `parent_code`.
- `list_topics_for_law` — Materias del vocabulario controlado asociadas a una norma.
- `suggest_auxiliary_filters` — Sugiere códigos de filtro a partir de texto libre.

## 🛠️ Calidad de vida para LLMs (4)

- `summarize_law_sections` — Esqueleto de una norma con el primer párrafo de cada bloque.
- `paginate_law_text` — Lee normas largas por páginas con cursor estable.
- `explain_law_structure` — Resumen compacto de la estructura con conteos.
- `normalize_boe_reference` — Normaliza citas libres (`Ley 40/2015`, `BOE del 3 de mayo de 2024`, etc.).

## 📄 Lectura de Documentos (2)

- `read_boe_document` — Lee el texto completo prefiriendo el XML oficial estructurado del BOE (con fallback automático a PDF).
- `read_boe_pdf` — Descarga y extrae texto de PDFs de boe.es con paginación (`start_page`, `max_pages`).

## 🔗 Recursos MCP

- `boe://help` — Esta guía
- `boe://status` — Estado de conectividad con la API del BOE
- `boe://legal-guide` — Ejemplos jurídicos verificados, formato de cita y advertencias de texto consolidado
- `boe://law/{law_id}` — Metadatos y análisis de una norma
- `boe://law/{law_id}/block/{block_id}` — Bloque concreto de una norma
- `boe://summary/{date}` — Sumario diario del BOE
- `boe://tables/{table_name}` — Tabla auxiliar oficial

## 💡 Consejos rápidos

- **Fechas:** `AAAAMMDD` (algunas herramientas avanzadas también aceptan `YYYY-MM-DD`)
- **IDs:** `BOE-A-YYYY-NNNNN` (ej: `BOE-A-2015-10566`)
- **Secciones:** `1` (Disposiciones generales), `2A` (Nombramientos), `2B` (Oposiciones), `3` (Otras disposiciones), `4` (Justicia), `5` (Anuncios)
"""

    def _get_legal_guide_content(self) -> str:
        """Devuelve la guía de uso jurídico y advertencias del texto consolidado."""
        from pathlib import Path

        # Buscar docs/ejemplos-juridicos.md relativo al repositorio si está disponible
        candidates = [
            Path(__file__).resolve().parents[2] / "docs" / "ejemplos-juridicos.md",
            Path.cwd() / "docs" / "ejemplos-juridicos.md",
        ]
        for path in candidates:
            if path.is_file():
                return path.read_text(encoding="utf-8")

        return (
            "# ⚖️ Advertencias de uso jurídico del texto consolidado del BOE\n\n"
            "El texto consolidado del BOE es **meramente informativo**, **carece de valor jurídico** "
            "y solo refleja modificaciones y derogaciones expresas "
            "(https://www.boe.es/datosabiertos/faq/consolidada.php).\n\n"
            "Antes de citar una norma:\n"
            "1. Verifica vigencia en la fecha relevante y posibles derogaciones o transitorias.\n"
            "2. Cita norma, identificador `BOE-A-...`, artículo/bloque exacto, fecha de consulta y enlace oficial.\n"
            "3. No inventes plazos, sanciones ni requisitos ausentes en el texto literal.\n"
            "4. Contrasta con la publicación oficial del BOE para escritos o asesoramiento.\n"
            "5. No incluyas datos personales de clientes ni expedientes en las consultas.\n"
        )

    async def _get_status_content(self) -> str:
        """Genera el contenido de estado del servicio."""
        try:
            if self.http_client:
                is_healthy = await self.http_client.health_check()
                if is_healthy:
                    return "✅ Servicio operativo - API del BOE accesible"
                else:
                    return "⚠️ Servicio con problemas - API del BOE no responde"
            else:
                return "❌ Servicio no inicializado"
        except Exception as e:
            return f"❌ Error verificando estado: {str(e)}"

    async def initialize(self):
        """Inicializa el servidor y sus dependencias."""
        logger.info("Inicializando servidor MCP BOE...")
        
        # Inicializar cliente HTTP
        self.http_client = BOEHTTPClient()
        
        # Inicializar herramientas
        self.legislation_tools = LegislationTools(self.http_client)
        self.summary_tools = SummaryTools(self.http_client)
        self.auxiliary_tools = AuxiliaryTools(self.http_client)
        self.analysis_tools = AnalysisTools(self.http_client)
        self.document_tools = DocumentTools(self.http_client)

        logger.info("Servidor MCP BOE inicializado correctamente")

    async def cleanup(self):
        """Limpia recursos al cerrar el servidor."""
        logger.info("Cerrando servidor MCP BOE...")
        
        if self.http_client:
            await self.http_client.close()
        
        logger.info("Servidor MCP BOE cerrado correctamente")

    def run(self):
        """Ejecuta el servidor MCP."""
        async def run_server():
            # Inicializar servidor
            await self.initialize()
            
            try:
                # Configuración de inicialización
                async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
                    await self.server.run(
                        read_stream,
                        write_stream,
                        InitializationOptions(
                            server_name="mcp-boe",
                            server_version="0.1.0",
                            capabilities=self.server.get_capabilities(
                                notification_options=NotificationOptions(),
                                experimental_capabilities={},
                            ),
                        ),
                    )
            finally:
                # Limpiar recursos
                await self.cleanup()

        # Ejecutar servidor
        if sys.platform == "win32":
            # En Windows, usar ProactorEventLoop para stdio
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        
        try:
            asyncio.run(run_server())
        except KeyboardInterrupt:
            logger.info("Servidor interrumpido por el usuario")
        except (BrokenPipeError, EOFError):
            logger.info("Conexión cerrada por el cliente")
        except Exception as e:
            logger.error(f"Error fatal en el servidor: {e}")
            sys.exit(1)


# ============================================================================
# FUNCIONES DE ENTRADA
# ============================================================================

def _build_arg_parser():
    """Construye el parser de argumentos CLI del servidor MCP BOE."""
    import argparse
    import os

    default_transport = os.getenv("MCP_TRANSPORT", "stdio")
    default_host = os.getenv("MCP_HOST", "0.0.0.0")
    default_port = int(os.getenv("PORT", "8000"))

    parser = argparse.ArgumentParser(description="Servidor MCP para el BOE")
    parser.add_argument(
        "--mode",
        choices=["server", "test", "diagnose"],
        default="server",
        help="Modo de operación (default: server)",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default=default_transport if default_transport in ("stdio", "streamable-http") else "stdio",
        help="Transporte MCP: stdio (local) o streamable-http (remoto)",
    )
    parser.add_argument(
        "--host",
        default=default_host,
        help="Host de escucha para streamable-http (default: MCP_HOST o 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help="Puerto de escucha para streamable-http (default: PORT o 8000)",
    )
    parser.add_argument(
        "--config",
        action="store_true",
        help="Usar configuración avanzada (activada por defecto)",
    )
    return parser


def main(argv: Sequence[str] | None = None):
    """Función principal del programa (soporta stdio local y streamable-http remoto)."""
    try:
        parser = _build_arg_parser()
        args = parser.parse_args(argv)
    except (SystemExit, ValueError):
        # Si se llama con --help o error en entorno sin stdout interactivo, propagar SystemExit normal
        raise

    if args.mode == "test":
        run_test()
        return
    if args.mode == "diagnose":
        run_diagnostics()
        return

    config = BOEMCPConfig()
    config.configure_logging()

    if args.transport == "streamable-http":
        from .http_server import run_http_server

        run_http_server(host=args.host, port=args.port, config=config)
        return

    logger.info(
        f"Iniciando MCP BOE Server v0.1.0 (stdio, timeout: {config.http_timeout}s, "
        f"retries: {config.max_retries})"
    )
    server = BOEMCPServerWithConfig(config)
    server.run()


# ============================================================================
# FUNCIONES AUXILIARES PARA TESTING Y DESARROLLO
# ============================================================================

async def test_server():
    """Función para probar el servidor en desarrollo."""
    server = BOEMCPServer()
    await server.initialize()
    
    try:
        # Probar conectividad
        status = await server._get_status_content()
        print(f"Estado: {status}")
        
        # Probar una herramienta simple
        if server.legislation_tools:
            results = await server.legislation_tools.search_consolidated_legislation({
                "query": "Constitución",
                "limit": 3
            })
            print(f"Resultados de prueba: {len(results)} elementos")
            if results:
                print(f"Primer resultado: {results[0].text[:200]}...")
    
    finally:
        await server.cleanup()


def run_test():
    """Ejecuta las pruebas de desarrollo."""
    asyncio.run(test_server())


# ============================================================================
# CONFIGURACIÓN ADICIONAL PARA DIFERENTES ENTORNOS
# ============================================================================

class BOEMCPConfig:
    """Configuración del servidor MCP BOE."""
    
    def __init__(self):
        import os
        
        # Configuración HTTP
        self.http_timeout = float(os.getenv('BOE_HTTP_TIMEOUT', '30.0'))
        self.max_retries = int(os.getenv('BOE_MAX_RETRIES', '3'))
        self.retry_delay = float(os.getenv('BOE_RETRY_DELAY', '1.0'))
        
        # Configuración de logging
        self.log_level = os.getenv('LOG_LEVEL', 'INFO').upper()
        
        # Cache TTL en memoria (activado por defecto)
        self.enable_cache = os.getenv('ENABLE_CACHE', 'true').lower() == 'true'
        
        # Rate limiting (para ser respetuosos con la API del BOE; 0 = desactivado)
        self.rate_limit_requests = int(os.getenv('RATE_LIMIT_REQUESTS', '60'))
        self.rate_limit_window = float(os.getenv('RATE_LIMIT_WINDOW', '60'))

    def configure_logging(self):
        """Configura el sistema de logging."""
        logging.basicConfig(
            level=getattr(logging, self.log_level, logging.INFO),
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.StreamHandler(sys.stderr)
            ]
        )


class BOEMCPServerWithConfig(BOEMCPServer):
    """Servidor MCP con configuración avanzada."""
    
    def __init__(self, config: BOEMCPConfig = None):
        super().__init__()
        self.config = config or BOEMCPConfig()
        self.config.configure_logging()

    async def initialize(self):
        """Inicializa el servidor con configuración personalizada."""
        logger.info("Inicializando servidor MCP BOE con configuración personalizada...")
        
        # Inicializar cliente HTTP con configuración
        self.http_client = BOEHTTPClient(
            timeout=self.config.http_timeout,
            max_retries=self.config.max_retries,
            retry_delay=self.config.retry_delay,
            enable_cache=self.config.enable_cache,
            rate_limit_requests=self.config.rate_limit_requests,
            rate_limit_window=self.config.rate_limit_window,
        )
        
        # Inicializar herramientas
        self.legislation_tools = LegislationTools(self.http_client)
        self.summary_tools = SummaryTools(self.http_client)
        self.auxiliary_tools = AuxiliaryTools(self.http_client)
        self.analysis_tools = AnalysisTools(self.http_client)
        self.document_tools = DocumentTools(self.http_client)

        logger.info("Servidor MCP BOE inicializado con configuración personalizada")


# ============================================================================
# PUNTO DE ENTRADA ALTERNATIVO CON CONFIGURACIÓN
# ============================================================================

def main_with_config():
    """Función principal con configuración avanzada."""
    config = BOEMCPConfig()
    logger.info(f"Iniciando MCP BOE Server v0.1.0 (timeout: {config.http_timeout}s, retries: {config.max_retries})")
    
    # Crear y ejecutar servidor
    server = BOEMCPServerWithConfig(config)
    server.run()


# ============================================================================
# UTILIDADES DE DIAGNÓSTICO
# ============================================================================

async def diagnose_connectivity():
    """Diagnostica la conectividad con la API del BOE."""
    print("🔍 Diagnosticando conectividad con la API del BOE...")
    print()
    
    client = BOEHTTPClient(timeout=10.0, max_retries=1)
    
    try:
        # Test 1: Conectividad básica
        print("1️⃣ Probando conectividad básica...")
        try:
            result = await client.search_legislation(limit=1)
            print("   ✅ Conectividad básica: OK")
        except Exception as e:
            print(f"   ❌ Conectividad básica: ERROR - {e}")
            return
        
        # Test 2: Búsqueda de legislación
        print("2️⃣ Probando búsqueda de legislación...")
        try:
            result = await client.search_legislation(
                query='{"query":{"query_string":{"query":"constitución"}}}', 
                limit=1
            )
            print("   ✅ Búsqueda de legislación: OK")
        except Exception as e:
            print(f"   ❌ Búsqueda de legislación: ERROR - {e}")
        
        # Test 3: Obtener norma específica
        print("3️⃣ Probando obtención de norma específica...")
        try:
            # Usar la Constitución como ejemplo
            result = await client.get_law_by_id("BOE-A-1978-31229", "metadatos")
            print("   ✅ Obtención de norma: OK")
        except Exception as e:
            print(f"   ❌ Obtención de norma: ERROR - {e}")
        
        # Test 4: Sumario BOE
        print("4️⃣ Probando sumario BOE...")
        try:
            from datetime import datetime
            today = datetime.now()
            # Probar con fecha reciente (día laborable)
            test_date = "20240529"  # Un día conocido que tiene BOE
            result = await client.get_boe_summary(test_date)
            print("   ✅ Sumario BOE: OK")
        except Exception as e:
            print(f"   ❌ Sumario BOE: ERROR - {e}")
        
        # Test 5: Tablas auxiliares
        print("5️⃣ Probando tablas auxiliares...")
        try:
            result = await client.get_auxiliary_table("departamentos")
            print("   ✅ Tablas auxiliares: OK")
        except Exception as e:
            print(f"   ❌ Tablas auxiliares: ERROR - {e}")
        
        print()
        print("✅ Diagnóstico completado. El servidor debería funcionar correctamente.")
        
    except Exception as e:
        print(f"❌ Error general durante el diagnóstico: {e}")
        
    finally:
        await client.close()


def run_diagnostics():
    """Ejecuta el diagnóstico de conectividad."""
    asyncio.run(diagnose_connectivity())


# ============================================================================
# HERRAMIENTAS DE LÍNEA DE COMANDOS
# ============================================================================

if __name__ == "__main__":
    main()