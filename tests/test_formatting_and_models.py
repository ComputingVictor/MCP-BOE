"""
Tests unitarios para utilidades de formateo (HTML->Markdown, tablas, fechas ES,
diffs unificados) y modelos Pydantic v2.
"""

from datetime import datetime
import warnings

import pytest
from pydantic import ValidationError

from mcp_boe.models.boe_models import (
    APIResponse,
    AuxiliaryTable,
    AuxiliaryTableEntry,
    CodedValue,
    ConsolidatedLawMetadata,
    LawVersionChange,
    SearchParameters,
    SearchQuery,
    SummaryDepartment,
    SummaryMetadata,
    TextBlock,
    TextBlockVersion,
    format_date_for_api,
    validate_boe_identifier,
    validate_date_format,
)
from mcp_boe.utils.formatting import (
    READ_ONLY_TOOL_ANNOTATIONS,
    clean_html_to_markdown,
    format_date_short,
    format_date_spanish,
    format_timestamp_short,
    generate_unified_diff,
    get_spanish_weekday,
)


# ---------------------------------------------------------------------------
# Utilidades de formateo HTML y tablas
# ---------------------------------------------------------------------------

def test_clean_html_decodes_entities_and_nbsp():
    raw = "<p>Art.&nbsp;1. &laquo;Régimen jurídico&raquo; &amp; principios.</p>"
    cleaned = clean_html_to_markdown(raw)
    assert "Art. 1. «Régimen jurídico» & principios." == cleaned
    assert "&nbsp;" not in cleaned
    assert "&amp;" not in cleaned


def test_clean_html_converts_table_to_markdown():
    raw = """
    <p>Tabla de retribuciones:</p>
    <table>
      <thead><tr><th>Grupo</th><th>Importe (&euro;)</th></tr></thead>
      <tbody>
        <tr><td>A1</td><td>1.300,00</td></tr>
        <tr><td>A2</td><td>1.100,00</td></tr>
      </tbody>
    </table>
    """
    cleaned = clean_html_to_markdown(raw)
    assert "| Grupo | Importe (€) |" in cleaned
    assert "| --- | --- |" in cleaned
    assert "| A1 | 1.300,00 |" in cleaned
    assert "| A2 | 1.100,00 |" in cleaned


def test_clean_html_preserves_lists_and_emphasis():
    raw = (
        "<p><strong>Título</strong> y <em>énfasis</em>.</p>"
        "<ul><li>Primero</li><li>Segundo</li></ul>"
    )
    cleaned = clean_html_to_markdown(raw)
    assert "**Título**" in cleaned
    assert "*énfasis*" in cleaned
    assert "• Primero" in cleaned
    assert "• Segundo" in cleaned


def test_clean_html_empty_input():
    assert clean_html_to_markdown("") == ""


# ---------------------------------------------------------------------------
# Fechas en español deterministas
# ---------------------------------------------------------------------------

def test_format_date_spanish_uses_spanish_months():
    assert format_date_spanish("20240529") == "29 de mayo de 2024"
    assert format_date_spanish("20151002") == "02 de octubre de 2015"
    assert format_date_spanish("20250101") == "01 de enero de 2025"


def test_format_date_spanish_invalid_passthrough():
    assert format_date_spanish("invalid") == "invalid"
    assert format_date_spanish("") == ""


def test_format_date_short():
    assert format_date_short("20240529") == "29/05/2024"
    assert format_date_short("bad") == "bad"


def test_format_timestamp_short():
    assert format_timestamp_short("20261130T134005Z") == "30/11/2026"
    assert format_timestamp_short("2023-10-09T12:23:33Z") == "09/10/2023"
    assert format_timestamp_short("20250403") == "03/04/2025"
    assert format_timestamp_short("desconocido") == "desconocido"
    assert format_timestamp_short("") == ""


def test_get_spanish_weekday():
    # 2024-05-29 fue miércoles
    assert get_spanish_weekday(datetime(2024, 5, 29)) == "Miércoles"
    # 2024-05-27 fue lunes
    assert get_spanish_weekday(datetime(2024, 5, 27)) == "Lunes"
    # 2024-06-02 fue domingo
    assert get_spanish_weekday(datetime(2024, 6, 2)) == "Domingo"


# ---------------------------------------------------------------------------
# Diff unificado
# ---------------------------------------------------------------------------

def test_generate_unified_diff_highlights_change_past_200_chars():
    prefix = "Párrafo común muy largo. " * 20  # > 400 chars
    old = f"{prefix}\nEl plazo máximo será de 10 días hábiles."
    new = f"{prefix}\nEl plazo máximo será de 20 días hábiles."

    diff = generate_unified_diff(old, new, from_label="2020", to_label="2024")
    assert "```diff" in diff
    assert "-El plazo máximo será de 10 días hábiles." in diff
    assert "+El plazo máximo será de 20 días hábiles." in diff


def test_generate_unified_diff_identical_returns_empty():
    assert generate_unified_diff("Igual", "Igual") == ""


def test_generate_unified_diff_truncates_large_diffs():
    old = "\n".join(f"Línea vieja {i}" for i in range(100))
    new = "\n".join(f"Línea nueva {i}" for i in range(100))
    diff = generate_unified_diff(old, new, max_lines=10)
    assert "diff truncado" in diff


def test_read_only_tool_annotations():
    assert READ_ONLY_TOOL_ANNOTATIONS.readOnlyHint is True
    assert READ_ONLY_TOOL_ANNOTATIONS.destructiveHint is False
    assert READ_ONLY_TOOL_ANNOTATIONS.idempotentHint is True
    assert READ_ONLY_TOOL_ANNOTATIONS.openWorldHint is True


# ---------------------------------------------------------------------------
# Modelos Pydantic v2 (sin warnings de deprecación)
# ---------------------------------------------------------------------------

def test_pydantic_models_validate_cleanly_without_deprecation_warnings():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")

        resp = APIResponse(status={"code": 200, "text": "ok"}, data={})
        assert resp.status["code"] == 200

        meta = ConsolidatedLawMetadata(
            fecha_actualizacion="2023-10-09T12:23:33Z",
            identificador="BOE-A-2015-10566",
            ambito=CodedValue(codigo="1", texto="Estatal"),
            departamento=CodedValue(codigo="7723", texto="Jefatura del Estado"),
            rango=CodedValue(codigo="1300", texto="Ley"),
            titulo="Ley 40/2015",
            diario="BOE",
            fecha_publicacion="20151002",
            diario_numero="236",
            estatus_derogacion="N",
            estatus_anulacion="N",
            vigencia_agotada="N",
            estado_consolidacion=CodedValue(codigo="1", texto="Finalizado"),
            url_html_consolidada="https://www.boe.es/buscar/act.php?id=BOE-A-2015-10566",
        )
        assert meta.identificador == "BOE-A-2015-10566"

        table = AuxiliaryTable(
            nombre="departamentos",
            descripcion="Departamentos",
            fecha_actualizacion="2024-01-01T00:00:00Z",
            entradas=[AuxiliaryTableEntry(codigo="7723", descripcion="Jefatura del Estado")],
            total_entradas=1,
        )
        assert table.total_entradas == 1

        params = SearchParameters(
            query=SearchQuery(date_range={"gte": "20200101", "lte": "20201231"}),
            from_date="20200101",
            to_date="20201231",
            offset=0,
            limit=20,
        )
        assert params.limit == 20

        change = LawVersionChange(
            unit_type="articulo",
            unit_id="a1",
            unit_title="Art. 1",
            change_type="modified",
        )
        assert change.change_type == "modified"

    dep_warnings = [w for w in caught if "PydanticDeprecated" in w.category.__name__]
    assert dep_warnings == []


def test_pydantic_validators_reject_invalid_values():
    with pytest.raises(ValidationError):
        APIResponse(status={"code": 200})

    with pytest.raises(ValidationError):
        SummaryMetadata(publicacion="INVALID", fecha_publicacion="20240529")

    with pytest.raises(ValidationError):
        SummaryDepartment(codigo="7723", nombre="Vacío")

    with pytest.raises(ValidationError):
        TextBlock(
            id="a1",
            tipo="tipo_invalido",
            titulo="Art 1",
            versiones=[
                TextBlockVersion(
                    fecha_publicacion="20200101",
                    id_norma="BOE-A-2020-1",
                    contenido_html="<p>x</p>",
                )
            ],
        )

    with pytest.raises(ValidationError):
        SearchParameters(limit=5000)

    with pytest.raises(ValidationError):
        LawVersionChange(
            unit_type="articulo",
            unit_id="a1",
            unit_title="Art 1",
            change_type="deleted",
        )


def test_identifier_and_date_helpers():
    assert validate_boe_identifier("BOE-A-2015-10566") is True
    assert validate_boe_identifier("BOE-S-2024-130") is True
    assert validate_boe_identifier("INVALID") is False

    assert validate_date_format("20240529") is True
    assert validate_date_format("20241399") is False
    assert validate_date_format("2024-05-29") is False

    assert format_date_for_api("2024-05-29") == "20240529"
    assert format_date_for_api(datetime(2024, 5, 29)) == "20240529"
    with pytest.raises(ValueError):
        format_date_for_api("29/05/2024")
