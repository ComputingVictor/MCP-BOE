"""
Herramientas MCP para leer documentos completos del BOE (XML estructurado y PDF).

Descarga documentos directamente desde boe.es con allowlist estricta de hosts
y validación de redirecciones para prevenir SSRF.
"""

import asyncio
import io
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

import httpx
from mcp.types import TextContent, Tool

from ..utils.formatting import READ_ONLY_TOOL_ANNOTATIONS, clean_html_to_markdown, format_date_short
from ..utils.http_client import BOEHTTPClient

logger = logging.getLogger(__name__)

# Tamaño máximo de PDF que procesamos (10 MB)
MAX_PDF_BYTES = 10 * 1024 * 1024

# Tamaño máximo de XML que procesamos (10 MB)
MAX_XML_BYTES = 10 * 1024 * 1024

# Caracteres máximos que devolvemos al LLM (~100 k tokens aprox.)
MAX_TEXT_CHARS = 80_000

# Allowlist estricta de host (SSRF)
ALLOWED_PDF_HOSTS = frozenset({"boe.es", "www.boe.es"})
MAX_REDIRECTS = 5
_USER_AGENT = "MCP-BOE/0.1.0 (https://github.com/ComputingVictor/MCP-BOE)"


def _host_allowed(url: str) -> bool:
    """True solo para https://(www.)boe.es/... — todo lo demás se rechaza."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_PDF_HOSTS


class DocumentTools:
    """Herramientas para leer documentos completos del BOE (XML y PDF)."""

    def __init__(self, http_client: Optional[BOEHTTPClient] = None) -> None:
        self.http_client = http_client

    def get_tools(self) -> List[Tool]:
        return [
            Tool(
                name="read_boe_pdf",
                description=(
                    "Descarga y extrae el texto de un documento PDF del BOE "
                    "(leyes, decretos, órdenes ministeriales, ceses, nombramientos, "
                    "anuncios, resoluciones, etc.) con soporte de paginación mediante start_page. "
                    "Acepta la URL directa del PDF (campo url_pdf de los sumarios) "
                    "o el identificador BOE (ej: BOE-A-2025-6192)."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "source": {
                            "type": "string",
                            "description": (
                                "URL completa del PDF (https://www.boe.es/boe/dias/…/BOE-A-…pdf) "
                                "o identificador BOE (ej: BOE-A-2025-6192 o BOE-A-2025-6192.pdf)"
                            ),
                        },
                        "start_page": {
                            "type": "integer",
                            "minimum": 1,
                            "default": 1,
                            "description": "Página inicial (1-indexed) desde la que empezar a leer (por defecto 1)",
                        },
                        "max_pages": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                            "default": 30,
                            "description": "Número máximo de páginas a leer desde start_page (por defecto 30)",
                        },
                    },
                    "required": ["source"],
                    "additionalProperties": False,
                },
            ),
            Tool(
                name="read_boe_document",
                description=(
                    "Descarga y lee el texto completo de cualquier documento del BOE (secciones I–V, "
                    "consolidado o no consolidado) prefiriendo el formato XML oficial estructurado "
                    "(más rápido, limpio y con tablas en Markdown) con fallback automático a PDF "
                    "si el XML no está disponible. Acepta un identificador BOE (ej: BOE-A-2025-6192) "
                    "o una URL directa de boe.es."
                ),
                annotations=READ_ONLY_TOOL_ANNOTATIONS,
                inputSchema={
                    "type": "object",
                    "properties": {
                        "source": {
                            "type": "string",
                            "description": (
                                "Identificador BOE (ej: BOE-A-2025-6192) o URL directa en boe.es "
                                "(XML, HTML o PDF)"
                            ),
                        },
                        "prefer_xml": {
                            "type": "boolean",
                            "default": True,
                            "description": "Intentar primero el XML oficial antes de recurrir al PDF (default: true)",
                        },
                        "max_chars": {
                            "type": "integer",
                            "minimum": 1000,
                            "maximum": 100000,
                            "default": MAX_TEXT_CHARS,
                            "description": "Máximo de caracteres a devolver (default: 80000)",
                        },
                    },
                    "required": ["source"],
                    "additionalProperties": False,
                },
            ),
        ]

    async def read_boe_pdf(self, arguments: Dict[str, Any]) -> List[TextContent]:
        source: str = arguments["source"].strip()
        start_page: int = arguments.get("start_page", 1)
        max_pages: int = arguments.get("max_pages", 30)

        if start_page < 1:
            return [TextContent(type="text", text="El parámetro start_page debe ser >= 1.")]

        url = await self._resolve_url(source)
        if url is None:
            return [
                TextContent(
                    type="text",
                    text=f"No se pudo construir una URL válida a partir de: {source}",
                )
            ]

        logger.info(f"Descargando PDF: {url} (start_page={start_page}, max_pages={max_pages})")

        try:
            pdf_bytes = await self._download_pdf(url)
        except Exception as e:
            return [TextContent(type="text", text=f"Error descargando el PDF ({url}): {e}")]

        try:
            text, total_pages, first_read, last_read = await asyncio.to_thread(
                self._extract_text_range, pdf_bytes, start_page, max_pages
            )
        except Exception as e:
            return [TextContent(type="text", text=f"Error extrayendo texto del PDF: {e}")]

        if start_page > total_pages:
            return [
                TextContent(
                    type="text",
                    text=(
                        f"La página inicial solicitada ({start_page}) supera el total de páginas "
                        f"del PDF ({total_pages}). Usa `start_page` entre 1 y {total_pages}."
                    ),
                )
            ]

        if not text.strip():
            return [
                TextContent(
                    type="text",
                    text=(
                        f"El PDF ({url}) no contiene texto extraíble en las páginas {first_read}-{last_read}. "
                        "Es posible que esté escaneado como imagen."
                    ),
                )
            ]

        truncated = len(text) > MAX_TEXT_CHARS
        if truncated:
            text = text[:MAX_TEXT_CHARS]

        pages_read = last_read - first_read + 1
        page_range_desc = (
            f"{pages_read} de {total_pages}"
            if first_read == 1
            else f"{first_read}-{last_read} ({pages_read} de {total_pages})"
        )

        header = (
            f"## 📄 Contenido del PDF\n"
            f"**Fuente:** {url}\n"
            f"**Páginas leídas:** {page_range_desc}"
        )
        if truncated:
            header += f" *(texto truncado a {MAX_TEXT_CHARS:,} caracteres)*"
        header += "\n\n---\n\n"

        footer = ""
        if last_read < total_pages:
            footer = (
                f"\n\n---\n"
                f"💡 Quedan {total_pages - last_read} página(s) sin leer. "
                f"Usa `read_boe_pdf` con `start_page: {last_read + 1}` para continuar."
            )

        return [TextContent(type="text", text=header + text + footer)]

    async def read_boe_document(self, arguments: Dict[str, Any]) -> List[TextContent]:
        """Lee un documento completo del BOE prefiriendo XML estructurado con fallback a PDF."""
        source: str = arguments["source"].strip()
        prefer_xml: bool = arguments.get("prefer_xml", True)
        max_chars: int = arguments.get("max_chars", MAX_TEXT_CHARS)

        if source.startswith("http") and not _host_allowed(source):
            return [
                TextContent(
                    type="text",
                    text=f"URL no permitida: solo se aceptan documentos de boe.es ({source})",
                )
            ]

        if prefer_xml:
            xml_url = self._resolve_xml_url(source)
            if xml_url:
                try:
                    xml_text = await self._download_xml(xml_url)
                    parsed = self._parse_boe_document_xml(xml_text, xml_url, max_chars)
                    if parsed:
                        return [TextContent(type="text", text=parsed)]
                except Exception as e:
                    logger.info(f"XML no disponible para {source} ({e}); intentando fallback a PDF")

        # Fallback a PDF
        return await self.read_boe_pdf({"source": source})

    # ------------------------------------------------------------------
    # Helpers privados
    # ------------------------------------------------------------------

    def _extract_boe_id(self, source: str) -> Optional[str]:
        """Extrae un identificador BOE/BORME desde un ID directo o una URL de boe.es."""
        m = re.search(r"\b((?:BOE|BORME)-[A-Z]-\d{4}-\d{1,5})\b", source, re.IGNORECASE)
        if m:
            return m.group(1).upper()
        return None

    def _resolve_xml_url(self, source: str) -> Optional[str]:
        """Construye la URL XML oficial de un documento del BOE si es posible."""
        if source.startswith("http"):
            if not _host_allowed(source):
                return None
            if "xml.php" in source or source.lower().endswith(".xml"):
                return source
            boe_id = self._extract_boe_id(source)
            if boe_id and boe_id.startswith("BOE-"):
                return f"https://www.boe.es/diario_boe/xml.php?id={boe_id}"
            return None

        boe_id = self._extract_boe_id(source.removesuffix(".pdf").removesuffix(".xml"))
        if boe_id and boe_id.startswith("BOE-"):
            return f"https://www.boe.es/diario_boe/xml.php?id={boe_id}"
        return None

    async def _fetch_safe(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        """Realiza un GET siguiendo redirecciones manualmente solo dentro de ALLOWED_PDF_HOSTS."""
        if not _host_allowed(url):
            raise ValueError(f"Host no permitido: solo se permiten URLs de boe.es ({url})")

        req_headers = {"User-Agent": _USER_AGENT}
        if headers:
            req_headers.update(headers)

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            headers=req_headers,
        ) as client:
            current_url = url
            for _ in range(MAX_REDIRECTS):
                response = await client.get(current_url)
                if not response.is_redirect:
                    return response
                current_url = urljoin(current_url, response.headers.get("location", ""))
                if not _host_allowed(current_url):
                    raise ValueError(f"Redirección fuera de boe.es bloqueada: {current_url}")
            raise ValueError("Demasiadas redirecciones")

    async def _download_xml(self, url: str) -> str:
        """Descarga el XML de un documento del BOE validando host y tamaño."""
        response = await self._fetch_safe(
            url,
            headers={"Accept": "application/xml, text/xml;q=0.9"},
            timeout=30.0,
        )
        response.raise_for_status()

        if len(response.content) > MAX_XML_BYTES:
            raise ValueError(
                f"El XML es demasiado grande ({len(response.content) / 1024 / 1024:.1f} MB)."
            )

        return response.text

    def _parse_boe_document_xml(
        self, xml_content: str, source_url: str, max_chars: int
    ) -> Optional[str]:
        """Extrae metadatos y texto limpio en Markdown desde el XML oficial del BOE."""
        from lxml import etree

        try:
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            root = etree.fromstring(xml_content.encode("utf-8"), parser=parser)
        except etree.XMLSyntaxError:
            return None

        # Comprobar si la respuesta es un error del BOE
        # IMPORTANTE: en el XML del BOE existe un <texto> dentro de <analisis><referencias>
        # antes del <texto> raíz del documento; buscar primero el hijo directo `root.find("texto")`.
        texto_el = root.find("texto")
        if texto_el is None:
            texto_el = root.find(".//texto")
        if root.find("error") is not None and texto_el is None:
            return None
        if texto_el is None:
            return None

        # Reconstruir HTML interno de <texto>
        partes_html = [
            etree.tostring(child, encoding="unicode", with_tail=True) for child in texto_el
        ]
        body_markdown = clean_html_to_markdown("".join(partes_html))
        if not body_markdown:
            return None

        metadatos = root.find("metadatos")
        if metadatos is None:
            metadatos = root.find(".//metadatos")
        titulo = (metadatos.findtext("titulo") or "").strip() if metadatos is not None else ""
        identificador = (
            (metadatos.findtext("identificador") or "").strip() if metadatos is not None else ""
        )
        departamento = (
            (metadatos.findtext("departamento") or "").strip() if metadatos is not None else ""
        )
        rango = (metadatos.findtext("rango") or "").strip() if metadatos is not None else ""
        fecha_pub = (
            (metadatos.findtext("fecha_publicacion") or "").strip()
            if metadatos is not None
            else ""
        )

        truncated = len(body_markdown) > max_chars
        if truncated:
            body_markdown = body_markdown[:max_chars]

        header_lines = [f"## 📄 {titulo or 'Documento del BOE'}"]
        if identificador:
            header_lines.append(f"**Identificador:** `{identificador}`")
        if rango:
            header_lines.append(f"**Rango:** {rango}")
        if departamento:
            header_lines.append(f"**Departamento:** {departamento}")
        if fecha_pub:
            header_lines.append(f"**Fecha de publicación:** {format_date_short(fecha_pub)}")
        header_lines.append(f"**Fuente XML:** {source_url}")
        if truncated:
            header_lines.append(f"*(texto truncado a {max_chars:,} caracteres)*")
        header_lines.append("\n---\n")

        return "\n".join(header_lines) + "\n" + body_markdown

    async def _resolve_url(self, source: str) -> str | None:
        """Convierte un identificador BOE o URL parcial en URL completa de PDF."""
        if source.startswith("http"):
            return source if _host_allowed(source) else None

        boe_id = source.removesuffix(".pdf").strip()

        parts = boe_id.split("-")
        if len(parts) < 4:
            return None

        diario = parts[0].lower()  # "boe" o "borme"

        # Intento 1: API de legislación consolidada (reutilizando http_client si existe)
        try:
            if self.http_client is not None:
                payload = await self.http_client.get_law_by_id(boe_id, "metadatos")
                data = payload.get("data") or {}
                if isinstance(data, list):
                    data = data[0] if data else {}
                fecha = self._normalize_fecha(data.get("fecha_publicacion", ""))
                if fecha:
                    yyyy, mm, dd = fecha[:4], fecha[4:6], fecha[6:]
                    return f"https://www.boe.es/{diario}/dias/{yyyy}/{mm}/{dd}/pdfs/{boe_id}.pdf"
            else:
                api_url = (
                    f"https://www.boe.es/datosabiertos/api/"
                    f"legislacion-consolidada/id/{boe_id}/metadatos"
                )
                r = await self._fetch_safe(
                    api_url, headers={"Accept": "application/json"}, timeout=15.0
                )
                if r.status_code == 200:
                    payload = r.json()
                    data = payload.get("data") or {}
                    if isinstance(data, list):
                        data = data[0] if data else {}
                    fecha = self._normalize_fecha(data.get("fecha_publicacion", ""))
                    if fecha:
                        yyyy, mm, dd = fecha[:4], fecha[4:6], fecha[6:]
                        return f"https://www.boe.es/{diario}/dias/{yyyy}/{mm}/{dd}/pdfs/{boe_id}.pdf"
        except Exception:
            pass

        # Intento 2: página HTML del BOE, que existe para CUALQUIER documento publicado
        try:
            html_url = f"https://www.boe.es/diario_boe/txt.php?id={boe_id}"
            r = await self._fetch_safe(html_url, headers={"Accept": "text/html"}, timeout=15.0)
            if r.status_code == 200:
                match = re.search(
                    r"/(?:boe|borme)/dias/(\d{4}/\d{2}/\d{2})/pdfs/",
                    r.text,
                )
                if match:
                    date_path = match.group(1)
                    return f"https://www.boe.es/{diario}/dias/{date_path}/pdfs/{boe_id}.pdf"
        except Exception:
            pass

        return None

    @staticmethod
    def _normalize_fecha(fecha: str) -> str | None:
        """Normaliza fecha a formato YYYYMMDD; acepta YYYYMMDD y YYYY-MM-DD."""
        if not fecha:
            return None
        if len(fecha) == 8 and fecha.isdigit():
            return fecha
        if len(fecha) == 10 and fecha[4] == "-" and fecha[7] == "-":
            return fecha.replace("-", "")
        return None

    async def _download_pdf(self, url: str) -> bytes:
        # follow_redirects=False + bucle manual, para poder
        # rechazar un 302 que salga de boe.es (con follow_redirects=True la
        # petición al host ajeno ya se habría hecho).
        if not _host_allowed(url):
            raise ValueError(f"Host no permitido: solo se descargan PDFs de boe.es ({url})")

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0),
            follow_redirects=False,
            headers={"User-Agent": _USER_AGENT},
        ) as client:
            for _ in range(MAX_REDIRECTS):
                response = await client.get(url)
                if not response.is_redirect:
                    break
                url = urljoin(url, response.headers.get("location", ""))
                if not _host_allowed(url):
                    raise ValueError(f"Redirección fuera de boe.es bloqueada: {url}")
            else:
                raise ValueError("Demasiadas redirecciones")

            response.raise_for_status()

            content_type = response.headers.get("content-type", "")
            if "pdf" not in content_type and not url.endswith(".pdf"):
                raise ValueError(f"La respuesta no es un PDF (Content-Type: {content_type})")

            if len(response.content) > MAX_PDF_BYTES:
                raise ValueError(
                    f"El PDF es demasiado grande ({len(response.content) / 1024 / 1024:.1f} MB). "
                    f"Límite: {MAX_PDF_BYTES // 1024 // 1024} MB."
                )

            return response.content

    def _extract_text(self, pdf_bytes: bytes, max_pages: int) -> tuple[str, int, int]:
        """Extrae texto del PDF desde la página 1. Devuelve (texto, total_páginas, páginas_leídas)."""
        text, total_pages, first_read, last_read = self._extract_text_range(
            pdf_bytes, start_page=1, max_pages=max_pages
        )
        pages_read = max(0, last_read - first_read + 1) if total_pages > 0 else 0
        return text, total_pages, pages_read

    def _extract_text_range(
        self, pdf_bytes: bytes, start_page: int = 1, max_pages: int = 30
    ) -> tuple[str, int, int, int]:
        """Extrae texto de un rango de páginas (1-indexed).

        Devuelve (texto, total_páginas, primera_página_leída, última_página_leída).
        """
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        total_pages = len(reader.pages)
        if total_pages == 0 or start_page > total_pages:
            return "", total_pages, start_page, start_page - 1

        start_idx = start_page - 1
        end_idx = min(start_idx + max_pages, total_pages)

        parts = []
        for i in range(start_idx, end_idx):
            page_text = reader.pages[i].extract_text() or ""
            if page_text.strip():
                parts.append(page_text)

        return "\n\n".join(parts), total_pages, start_page, end_idx
