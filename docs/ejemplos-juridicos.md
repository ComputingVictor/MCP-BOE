# ⚖️ Ejemplos jurídicos verificados y advertencias de uso del texto consolidado

Esta guía ofrece pautas prácticas, ejemplos verificados contra la API oficial del BOE y una lista de comprobación para usar **MCP-BOE** con rigor jurídico y reducir los errores habituales de los LLM (citas imprecisas, normas derogadas, redacciones desactualizadas, plazos inventados o confusión entre texto consolidado y publicación oficial).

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
4. **Fecha de la versión consolidada y fecha de consulta** (más la fecha de vigencia del bloque si el artículo fue modificado; clave para la trazabilidad temporal).
5. **Enlace oficial** a `boe.es` (URL consolidada, ELI y/o PDF oficial de publicación).
6. **Advertencia expresa** indicando que el texto consolidado consultado es meramente informativo y debe contrastarse con la publicación oficial.

### Plantilla de cita

```markdown
- **Norma:** [Título oficial completo]
- **Identificador:** `BOE-A-AAAA-NNNNN`
- **Precepto:** [Artículo / Disposición] (bloque `id`)
- **Versión / Trazabilidad temporal:** bloque en vigor desde [DD/MM/AAAA]; texto consolidado actualizado el [DD/MM/AAAA] (consultado el [DD/MM/AAAA])
- **Enlace oficial:** https://www.boe.es/buscar/act.php?id=BOE-A-AAAA-NNNNN
- **Nota:** El texto consolidado del BOE es meramente informativo y carece de valor jurídico; contrástese con la publicación oficial.
```

---

## 2. Ejemplo verificado: norma vigente y cita precisa

### Caso: igualdad ante la ley en la Constitución Española

- **Consulta recomendada con MCP-BOE:**
  1. `get_law_metadata({"law_id": "BOE-A-1978-31229"})` → comprueba vigencia, fecha de publicación (`29/12/1978`), fecha de última actualización consolidada y enlace oficial.
  2. `get_law_text_block({"law_id": "BOE-A-1978-31229", "block_id": "a14"})` → obtiene la redacción literal del artículo 14.

- **Texto literal del precepto (Constitución Española, art. 14):**
  > «Los españoles son iguales ante la ley, sin que pueda prevalecer discriminación alguna por razón de nacimiento, raza, sexo, religión, opinión o cualquier otra condición o circunstancia personal o social.»

- **Respuesta verificada (correcta):**
  > El artículo 14 de la **Constitución Española** (`BOE-A-1978-31229`, bloque `a14`, norma vigente) reconoce el principio de igualdad de los españoles ante la ley y prohíbe cualquier discriminación por razón de nacimiento, raza, sexo, religión, opinión o cualquier otra condición o circunstancia personal o social.
  >
  > El precepto **no establece plazos, sanciones ni requisitos procedimentales** adicionales.
  >
  > - **Versión / Consulta:** redacción en vigor desde `29/12/1978`; texto consolidado actualizado el `04/11/2026` (consultado el `29/12/2026`).
  > - **Enlace oficial:** https://www.boe.es/buscar/act.php?id=BOE-A-1978-31229
  > - *Nota: texto consolidado de carácter meramente informativo; para fines jurídicos, contrastar con la publicación oficial del BOE.*

---

## 3. Ejemplo verificado: norma vigente frente a norma derogada

### Caso: protección de datos personales — LO 3/2018 frente a LO 15/1999

Un error frecuente en LLMs es citar la antigua **LOPD (Ley Orgánica 15/1999)** como si siguiera vigente en bloque, o ignorar las salvedades de su derogación.

- **Verificación recomendada con MCP-BOE:**
  1. `get_law_metadata({"law_id": "BOE-A-2018-16673"})` → **Ley Orgánica 3/2018**, de 5 de diciembre, de Protección de Datos Personales y garantía de los derechos digitales (**vigente**; consolidación actualizada el `08/10/2026`).
  2. `find_related_laws({"law_id": "BOE-A-1999-23750", "relation_type": "derogated_by"})` (o `get_consolidated_law` con `include_analysis: true`) → muestra `SE DEROGA con las excepciones indicadas, por Ley Orgánica 3/2018, de 5 de diciembre` (`BOE-A-2018-16673`).
  3. `get_law_text_block({"law_id": "BOE-A-2018-16673", "block_id": "dd"})` → permite comprobar el alcance exacto de la derogación (con efectos de **7 de diciembre de 2018**) y la excepción relativa a la **disposición adicional decimocuarta** (y la disposición transitoria cuarta) de la LO 3/2018.

  > ⚠️ **Matiz técnico real de la API del BOE:** en `/metadatos`, `BOE-A-1999-23750` figura con `estatus_derogacion: "N"` precisamente porque la derogación tiene excepciones (no es absoluta). Por eso **no basta con consultar solo `get_law_metadata`**: hay que revisar siempre el análisis jurídico (`find_related_laws` / `get_consolidated_law`) para detectar derogaciones parciales o con salvedades.

- **Comparativa verificada (consultada el `29/12/2026`):**

| Norma | Identificador | Estado | Consolidación BOE | Matiz jurídico clave |
|---|---|---|---|---|
| **Ley Orgánica 3/2018** (LOPDGDD) | `BOE-A-2018-16673` | ✅ Vigente | `08/10/2026` | Norma general vigente en España (junto con el RGPD). En vigor desde `07/12/2018`. |
| **Ley Orgánica 15/1999** (LOPD) | `BOE-A-1999-23750` | 🚫 Derogada (con excepciones) | `26/06/2026` | Derogada con efectos de **7 de diciembre de 2018**, sin perjuicio de la excepción prevista en la **disposición adicional decimocuarta** (y el régimen transitorio correspondiente). |

- **Tip MCP-BOE:**
  - `search_consolidated_legislation` excluye normas marcadas como derogadas por defecto (`include_derogated: false`). Si necesitas revisar normativa histórica aplicable a hechos anteriores al 7 de diciembre de 2018, usa `include_derogated: true` y/o `get_law_text_block` con el parámetro `date` (consulta *point-in-time*).

---

## 4. Ejemplo procesal verificado: costas en la LEC (arts. 394 y 245) y trazabilidad temporal

### Caso: condena en costas de primera instancia e impugnación / exoneración en la Ley 1/2000 (LEC)

Las normas procesales sufren reformas frecuentes con impacto directo en procedimientos en curso o recientes. Un ejemplo paradigmático es la reforma de los **artículos 394 y 245 de la Ley 1/2000, de 7 de enero, de Enjuiciamiento Civil (`BOE-A-2000-323`)** operada por la **Ley Orgánica 1/2025, de 2 de enero (`BOE-A-2025-76`)**, publicada el `03/01/2025` y **con efectos desde el `03/04/2025`**:

- **Artículo 394 LEC (`a394`):** mantiene el criterio del vencimiento objetivo y las serias dudas de hecho o de derecho, pero incorpora la incidencia procesal de rehusar injustificadamente un **medio adecuado de solución de controversias (MASC)**, eleva la valoración de pretensiones inestimables a efectos del límite del tercio a **24.000 euros** (art. 394.3) y añade la exención de costas a la parte requirente cuando la requerida rehusó negociar (art. 394.4).
- **Artículo 245 LEC (`a245`):** regula la impugnación de la tasación de costas (partidas indebidas o excesivas) e introduce en el **art. 245.5** la solicitud de **exoneración o moderación de costas** por la parte condenada cuando formuló una propuesta en un MASC sustancialmente coincidente con la resolución judicial final.

- **Flujo recomendado con MCP-BOE (vigente + histórico + diff):**
  1. `get_law_metadata({"law_id": "BOE-A-2000-323"})` → verifica la fecha de última actualización consolidada (`30/11/2026`) y el enlace oficial.
  2. `get_law_text_block({"law_id": "BOE-A-2000-323", "block_id": "a394"})` y `get_law_text_block({"law_id": "BOE-A-2000-323", "block_id": "a245"})` → devuelve la redacción actual (**en vigor desde `03/04/2025`**, publicada el `03/01/2025`, norma modificadora `BOE-A-2025-76`) junto con su historial de versiones.
  3. `get_law_text_block({"law_id": "BOE-A-2000-323", "block_id": "a394", "date": "20240101"})` → consulta *point-in-time* para pleitos regidos por la redacción anterior a la LO 1/2025 (en vigor desde `01/01/2002`).
  4. `compare_law_versions({"law_id": "BOE-A-2000-323", "from_date": "20240101", "to_date": "20250501"})` → genera el diff unificado exacto entre la redacción anterior y la posterior al `03/04/2025`.

- **Cita procesal verificada (ejemplo completo):**
  - **Norma:** Ley 1/2000, de 7 de enero, de Enjuiciamiento Civil.
  - **Identificador:** `BOE-A-2000-323`
  - **Preceptos:** Artículo 394 (`a394`, condena en costas de la primera instancia) y Artículo 245 (`a245`, impugnación de la tasación de costas y solicitud de exoneración o moderación).
  - **Versión / Trazabilidad temporal:** redacción en vigor desde `03/04/2025` (publicada el `03/01/2025`, reforma por LO 1/2025 `BOE-A-2025-76`); texto consolidado actualizado el `30/11/2026` (consultado el `29/12/2026`).
  - **Enlace oficial:** https://www.boe.es/buscar/act.php?id=BOE-A-2000-323
  - **Advertencia sobre remisiones internas:** el **art. 245.1** remite al plazo «a que se refiere el apartado 1 del artículo anterior»; antes de citar un plazo concreto de impugnación, debe recuperarse también el **art. 244 LEC** (`block_id: "a244"`) y comprobar el régimen transitorio de la LO 1/2025 (`BOE-A-2025-76`) para procedimientos iniciados antes del `03/04/2025`.
  - **Nota:** El texto consolidado del BOE es meramente informativo y carece de valor jurídico; contrástese con la publicación oficial.

---

## 5. Ejemplo negativo: no inventar plazos ni contenido ausente

### Pregunta trampa habitual
> *«Según el artículo 14 de la Constitución Española, ¿qué plazo tengo para presentar una reclamación por discriminación?»*

### ❌ Respuesta incorrecta (alucinación)
> *«El artículo 14 de la Constitución Española establece un plazo de 20 días / 1 año para reclamar por discriminación...»*

### ✅ Respuesta correcta y verificada
> Tras consultar el texto literal del artículo 14 de la **Constitución Española** (`BOE-A-1978-31229`, bloque `a14`; redacción en vigor desde `29/12/1978`, texto consolidado actualizado el `04/11/2026`, consultado el `29/12/2026`), **ese precepto no establece ningún plazo para reclamar** ni regula un procedimiento concreto: se limita a proclamar la igualdad ante la ley y la prohibición de discriminación.
>
> Para determinar el plazo aplicable es necesario identificar la vía jurisdiccional correspondiente (constitucional, contencioso-administrativa, laboral, civil o penal) y consultar la norma procesal específica en el BOE (por ejemplo, la Ley Orgánica del Tribunal Constitucional para el recurso de amparo o la ley procesal del orden competente).

**Regla de oro:** si un dato (plazo, sanción, excepción, umbral económico o requisito) no aparece literalmente en el bloque recuperado con `get_law_text_block` o `read_boe_document` —o si el precepto remite a otro artículo, como ocurre en el art. 245.1 LEC respecto al art. 244—, **el modelo debe decirlo expresamente o consultar el artículo remitido**, nunca inferirlo ni completarlo de memoria.

---

## 6. Checklist antes de citar una norma

Antes de incorporar una respuesta generada con MCP-BOE a un informe, escrito o asesoramiento, comprueba todos los puntos:

- [ ] **Vigencia en la fecha relevante:** ¿se ha comprobado si la norma está vigente hoy *y* qué redacción regía en la fecha de los hechos o del inicio del procedimiento? (Usar `get_law_metadata`, `compare_law_versions` o `get_law_text_block` con `date`).
- [ ] **Trazabilidad temporal completa:** ¿constan en la cita la fecha de vigencia del bloque, la fecha de última actualización consolidada y la fecha de consulta?
- [ ] **Existencia y literalidad del precepto:** ¿existe realmente el artículo citado y su texto literal respalda exactamente la afirmación, sin añadir plazos, sanciones ni requisitos ausentes (y verificando cualquier remisión a otros artículos)?
- [ ] **Modificaciones y disposiciones de cierre:** ¿se han revisado modificaciones posteriores (`find_related_laws` / `list_related_laws`), derogaciones parciales y disposiciones adicionales, transitorias y derogatorias?
- [ ] **Identificador y enlace oficial:** ¿incluye la cita el identificador `BOE-A-...` y el enlace directo a `boe.es`?
- [ ] **Contraste con la publicación oficial:** ¿se ha contrastado el texto consolidado (meramente informativo) con la publicación oficial del BOE (`read_boe_document` / PDF oficial) antes de usarlo en escritos o asesoramiento jurídico?
- [ ] **Confidencialidad y protección de datos:** ¿se ha verificado que en los prompts y consultas enviadas al LLM **no se incluyen datos personales de clientes, terceros ni expedientes confidenciales**?
