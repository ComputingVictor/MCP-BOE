"""
Utilidades compartidas de formateo, limpieza HTML, fechas en español,
diffs de texto y anotaciones MCP para el servidor MCP-BOE.
"""

import difflib
import html
import re
from datetime import datetime
from typing import List, Optional

from mcp.types import ToolAnnotations

# Anotaciones MCP estándar para todas las herramientas de solo lectura del BOE
READ_ONLY_TOOL_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

# Nombres de meses y días en español (independientes del locale del SO)
_MESES_ES = (
    "",
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)

_DIAS_SEMANA_ES = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)


def get_spanish_weekday(dt: datetime) -> str:
    """Devuelve el nombre del día de la semana en español para un datetime."""
    return _DIAS_SEMANA_ES[dt.weekday()]


def format_date_spanish(date_str: str) -> str:
    """Formatea una fecha AAAAMMDD como 'DD de mes de AAAA' en español.

    Si el formato no es AAAAMMDD válido, devuelve la cadena original.
    """
    if not date_str or len(date_str) != 8 or not date_str.isdigit():
        return date_str
    try:
        dt = datetime.strptime(date_str, "%Y%m%d")
        return f"{dt.day:02d} de {_MESES_ES[dt.month]} de {dt.year}"
    except ValueError:
        return date_str


def format_date_short(date_str: str) -> str:
    """Formatea una fecha AAAAMMDD como 'DD/MM/AAAA'."""
    if not date_str or len(date_str) != 8 or not date_str.isdigit():
        return date_str
    try:
        dt = datetime.strptime(date_str, "%Y%m%d")
        return dt.strftime("%d/%m/%Y")
    except ValueError:
        return date_str


def format_timestamp_short(ts: str) -> str:
    """Formatea timestamps del BOE ('20261130T134005Z', '2023-10-09T12:23:33Z' o 'AAAAMMDD') a 'DD/MM/AAAA'."""
    if not ts:
        return ts
    raw = str(ts).strip()
    if len(raw) >= 8 and raw[:8].isdigit():
        return format_date_short(raw[:8])
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return format_date_short(raw[:10].replace("-", ""))
    return raw


def _convert_html_table_to_markdown(match: re.Match[str]) -> str:
    """Convierte un bloque <table>...</table> HTML a tabla Markdown legible."""
    table_html = match.group(0)
    rows: List[List[str]] = []

    for row_match in re.finditer(
        r"<tr[^>]*>(.*?)</tr>", table_html, flags=re.DOTALL | re.IGNORECASE
    ):
        row_inner = row_match.group(1)
        cells: List[str] = []
        for cell_match in re.finditer(
            r"<t[hd][^>]*>(.*?)</t[hd]>", row_inner, flags=re.DOTALL | re.IGNORECASE
        ):
            raw_cell = cell_match.group(1)
            cell_text = re.sub(r"<br\s*/?>", " ", raw_cell, flags=re.IGNORECASE)
            cell_text = re.sub(r"<[^>]+>", "", cell_text)
            cell_text = html.unescape(cell_text).replace("\xa0", " ")
            cell_text = re.sub(r"\s+", " ", cell_text).strip()
            cell_text = cell_text.replace("|", "\\|")
            cells.append(cell_text)
        if cells:
            rows.append(cells)

    if not rows:
        return ""

    num_cols = max(len(r) for r in rows)
    normalized = [r + [""] * (num_cols - len(r)) for r in rows]

    header = "| " + " | ".join(normalized[0]) + " |"
    separator = "| " + " | ".join("---" for _ in range(num_cols)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]

    return "\n\n" + "\n".join([header, separator, *body]) + "\n\n"


def clean_html_to_markdown(html_content: str) -> str:
    """Convierte HTML del BOE a texto Markdown limpio.

    - Convierte tablas HTML (<table>) en tablas Markdown
    - Preserva párrafos, saltos de línea, listas y énfasis
    - Decodifica entidades HTML (&nbsp;, &laquo;, &amp;, etc.)
    """
    if not html_content:
        return ""

    text = html_content

    # 1. Convertir tablas HTML a Markdown antes de eliminar etiquetas
    text = re.sub(
        r"<table[^>]*>.*?</table>",
        _convert_html_table_to_markdown,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    # 2. Saltos de línea explícitos y párrafos
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<p[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)

    # 3. Listas
    text = re.sub(r"<li[^>]*>", "\n• ", text, flags=re.IGNORECASE)
    text = re.sub(r"</li>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?[uo]l[^>]*>", "\n", text, flags=re.IGNORECASE)

    # 4. Énfasis
    text = re.sub(
        r"<(?:strong|b)[^>]*>(.*?)</(?:strong|b)>",
        r"**\1**",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(
        r"<(?:em|i)[^>]*>(.*?)</(?:em|i)>",
        r"*\1*",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    # 5. Eliminar etiquetas HTML restantes y decodificar entidades
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")

    # 6. Normalizar espacios en blanco y saltos de línea excesivos
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def generate_unified_diff(
    old_text: Optional[str],
    new_text: Optional[str],
    from_label: str = "Antes",
    to_label: str = "Después",
    max_lines: int = 80,
) -> str:
    """Genera un diff unificado legible entre dos versiones de un bloque de texto."""
    old_lines = [line for line in (old_text or "").splitlines() if line.strip()]
    new_lines = [line for line in (new_text or "").splitlines() if line.strip()]

    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
            n=1,
        )
    )

    if not diff_lines:
        return ""

    truncated = len(diff_lines) > max_lines
    shown = diff_lines[:max_lines]
    result = "```diff\n" + "\n".join(shown) + "\n```"
    if truncated:
        result += f"\n*(diff truncado a {max_lines} líneas de {len(diff_lines)})*"
    return result
