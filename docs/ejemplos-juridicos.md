# ⚖️ Ejemplos jurídicos verificados y advertencias de uso del texto consolidado

Esta guía ofrece pautas prácticas, ejemplos verificados y una lista de comprobación para usar **MCP-BOE** con rigor jurídico y reducir los errores habituales de los LLM (citas imprecisas, normas derogadas, plazos inventados o confusión entre texto consolidado y publicación oficial).

---

## ⚠️ Advertencia sobre el texto consolidado del BOE

> **Aviso importante:** De acuerdo con la propia Agencia Estatal Boletín Oficial del Estado, el **texto consolidado** que ofrece el BOE tiene carácter **meramente informativo** y **carece de valor jurídico**. Solo incorpora modificaciones y derogaciones **expresas** (no las tácitas ni interpretaciones jurisprudenciales). Para cualquier fin jurídico —escritos procesales, contratos, dictámenes o asesoramiento— debe consultarse y contrastarse siempre la **publicación oficial** en el BOE.
>
> Fuente oficial: [Preguntas frecuentes sobre Legislación Consolidada (BOE)](https://www.boe.es/datosabiertos/faq/consolidada.php)

---

## 1. Formato de cita recomendado

Cuando se cite una norma consultada a través de MCP-BOE, se recomienda incluir siempre estos seis elementos:

1. **Norma y título completo** (rango, número, fecha y título oficial).
2. **Identificador BOE** (`BOE-A-AAAA-NNNNN`).
3. **Artículo o bloque exacto** consultado (ej. `Artículo 14`, bloque `a14`, o disposición adicional/transitoria/derogatoria).
4. **Fecha de la versión consolidada o fecha de consulta** (especialmente relevante si los hechos analizados son pasados).
5. **Enlace oficial** a `boe.es` (URL consolidada, ELI y/o PDF oficial de publicación).
6. **Advertencia expresa** indicando que el texto consolidado consultado es meramente informativo y debe contrastarse con la publicación oficial.

### Plantilla de cita

```markdown
- **Norma:** [Título oficial completo]
- **Identificador:** `BOE-A-AAAA-NNNNN`
- **Precepto:** [Artículo / Disposición] (bloque `id`)
- **Versión / Consulta:** texto consolidado vigente a [DD/MM/AAAA] (consultado el [DD/MM/AAAA])
- **Enlace oficial:** https://www.boe.es/buscar/act.php?id=BOE-A-AAAA-NNNNN
- **Nota:** El texto consolidado del BOE es meramente informativo y carece de valor jurídico; contrástese con la publicación oficial.
```

---

## 2. Ejemplo verificado: norma vigente y cita precisa

### Caso: igualdad ante la ley en la Constitución Española

- **Consulta recomendada con MCP-BOE:**
  1. `get_law_metadata({"law_id": "BOE-A-1978-31229"})` → comprueba vigencia, fecha de publicación (`29/12/1978`) y enlace oficial.
  2. `get_law_text_block({"law_id": "BOE-A-1978-31229", "block_id": "a14"})` → obtiene la redacción literal del artículo 14.

- **Texto literal del precepto (Constitución Española, art. 14):**
  > «Los españoles son iguales ante la ley, sin que pueda prevalecer discriminación alguna por razón de nacimiento, raza, sexo, religión, opinión o cualquier otra condición o circunstancia personal o social.»

- **Respuesta verificada (correcta):**
  > El artículo 14 de la **Constitución Española** (`BOE-A-1978-31229`, bloque `a14`, norma vigente) reconoce el principio de igualdad de los españoles ante la ley y prohíbe cualquier discriminación por razón de nacimiento, raza, sexo, religión, opinión o cualquier otra condición o circunstancia personal o social.
  >
  > El precepto **no establece plazos, sanciones ni requisitos procedimentales** adicionales.
  >
  > - Enlace oficial: https://www.boe.es/buscar/act.php?id=BOE-A-1978-31229
  > - *Nota: texto consolidado de carácter meramente informativo; para fines jurídicos, contrastar con la publicación oficial del BOE.*

---

## 3. Ejemplo verificado: norma vigente frente a norma derogada

### Caso: protección de datos personales — LO 3/2018 frente a LO 15/1999

Un error frecuente en LLMs es citar la antigua **LOPD (Ley Orgánica 15/1999)** como si siguiera vigente en bloque, o ignorar las salvedades de su derogación.

- **Verificación recomendada con MCP-BOE:**
  1. `get_law_metadata({"law_id": "BOE-A-2018-16673"})` → **Ley Orgánica 3/2018**, de 5 de diciembre, de Protección de Datos Personales y garantía de los derechos digitales (**vigente**).
  2. `find_related_laws({"law_id": "BOE-A-1999-23750", "relation_type": "derogated_by"})` (o `get_consolidated_law` con `include_analysis: true`) → muestra `SE DEROGA con las excepciones indicadas, por Ley Orgánica 3/2018, de 5 de diciembre` (`BOE-A-2018-16673`).
  3. `get_law_text_block({"law_id": "BOE-A-2018-16673", "block_id": "dd"})` → permite comprobar el alcance exacto de la derogación (con efectos de **7 de diciembre de 2018**) y la excepción relativa a la **disposición adicional decimocuarta** de la LO 3/2018.

  > ⚠️ **Matiz técnico real de la API del BOE:** en `/metadatos`, `BOE-A-1999-23750` figura con `estatus_derogacion: "N"` precisamente porque la derogación tiene excepciones (no es absoluta). Por eso **no basta con consultar solo `get_law_metadata`**: hay que revisar siempre el análisis jurídico (`find_related_laws` / `get_consolidated_law`) para detectar derogaciones parciales o con salvedades.

- **Comparativa verificada:**

| Norma | Identificador | Estado | Matiz jurídico clave |
|---|---|---|---|
| **Ley Orgánica 3/2018** (LOPDGDD) | `BOE-A-2018-16673` | ✅ Vigente | Norma general vigente en España (junto con el RGPD). |
| **Ley Orgánica 15/1999** (LOPD) | `BOE-A-1999-23750` | 🚫 Derogada | Derogada con efectos de **7 de diciembre de 2018**, sin perjuicio de la excepción prevista en la **disposición adicional decimocuarta** (y el régimen transitorio correspondiente). |

- **Tip MCP-BOE:**
  - `search_consolidated_legislation` excluye normas derogadas por defecto (`include_derogated: false`). Si necesitas revisar normativa histórica aplicable a hechos anteriores al 7 de diciembre de 2018, usa `include_derogated: true` y/o `get_law_text_block` con el parámetro `date` (consulta *point-in-time*).

---

## 4. Ejemplo negativo: no inventar plazos ni contenido ausente

### Pregunta trampa habitual
> *«Según el artículo 14 de la Constitución Española, ¿qué plazo tengo para presentar una reclamación por discriminación?»*

### ❌ Respuesta incorrecta (alucinación)
> *«El artículo 14 de la Constitución Española establece un plazo de 20 días / 1 año para reclamar por discriminación...»*

### ✅ Respuesta correcta y verificada
> Tras consultar el texto literal del artículo 14 de la **Constitución Española** (`BOE-A-1978-31229`, bloque `a14`), **ese precepto no establece ningún plazo para reclamar** ni regula un procedimiento concreto: se limita a proclamar la igualdad ante la ley y la prohibición de discriminación.
>
> Para determinar el plazo aplicable es necesario identificar la vía jurisdiccional correspondiente (constitucional, contencioso-administrativa, laboral, civil o penal) y consultar la norma procesal específica en el BOE (por ejemplo, la Ley Orgánica del Tribunal Constitucional para el recurso de amparo o la ley procesal del orden competente).

**Regla de oro:** si un dato (plazo, sanción, excepción, umbral económico o requisito) no aparece literalmente en el bloque recuperado con `get_law_text_block` o `read_boe_document`, **el modelo debe decirlo expresamente** y nunca inferirlo ni completarlo de memoria.

---

## 5. Checklist antes de citar una norma

Antes de incorporar una respuesta generada con MCP-BOE a un informe, escrito o asesoramiento, comprueba todos los puntos:

- [ ] **Vigencia en la fecha relevante:** ¿se ha comprobado si la norma está vigente hoy *y* si lo estaba en la fecha de los hechos? (Usar `get_law_metadata`, `compare_law_versions` o `get_law_text_block` con `date`).
- [ ] **Existencia y literalidad del precepto:** ¿existe realmente el artículo citado y su texto literal respalda exactamente la afirmación, sin añadir plazos, sanciones ni requisitos ausentes?
- [ ] **Modificaciones y disposiciones de cierre:** ¿se han revisado modificaciones posteriores (`find_related_laws` / `list_related_laws`), derogaciones parciales y disposiciones adicionales, transitorias y derogatorias?
- [ ] **Identificador y enlace oficial:** ¿incluye la cita el identificador `BOE-A-...` y el enlace directo a `boe.es`?
- [ ] **Contraste con la publicación oficial:** ¿se ha contrastado el texto consolidado (meramente informativo) con la publicación oficial del BOE (`read_boe_document` / PDF oficial) antes de usarlo en escritos o asesoramiento jurídico?
- [ ] **Confidencialidad y protección de datos:** ¿se ha verificado que en los prompts y consultas enviadas al LLM **no se incluyen datos personales de clientes, terceros ni expedientes confidenciales**?
