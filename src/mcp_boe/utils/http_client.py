"""
Cliente HTTP para interactuar con la API del BOE.

Este módulo proporciona una interfaz asíncrona y robusta para realizar
peticiones a la API del Boletín Oficial del Estado, con caché TTL en memoria,
rate limiting opcional y reintentos con backoff exponencial + jitter.
"""

import asyncio
from collections import OrderedDict, deque
from datetime import datetime
import json
import logging
import random
import re
import time
from typing import Any, Deque, Dict, Optional, Tuple

import httpx
from httpx import HTTPStatusError, RequestError, Response, TimeoutException

from ..models.boe_models import APIError, APIResponse

logger = logging.getLogger(__name__)


class _TTLCache:
    """Caché en memoria con expiración TTL y límite máximo de entradas (LRU)."""

    def __init__(self, max_size: int = 512) -> None:
        self._max_size = max_size
        self._store: OrderedDict[str, Tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Tuple[bool, Any]:
        entry = self._store.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            del self._store[key]
            return False, None
        self._store.move_to_end(key)
        return True, value

    def set(self, key: str, value: Any, ttl: float) -> None:
        if ttl <= 0:
            return
        expires_at = time.monotonic() + ttl
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)


class _RateLimiter:
    """Limitador de tasa por ventana deslizante compatible con asyncio."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._timestamps: Deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if self.max_requests <= 0 or self.window_seconds <= 0:
            return

        while True:
            wait_time = 0.0
            async with self._lock:
                now = time.monotonic()
                while self._timestamps and now - self._timestamps[0] >= self.window_seconds:
                    self._timestamps.popleft()

                if len(self._timestamps) < self.max_requests:
                    self._timestamps.append(now)
                    return

                wait_time = self.window_seconds - (now - self._timestamps[0])

            if wait_time > 0:
                logger.debug(f"Rate limit alcanzado, esperando {wait_time:.2f}s")
                await asyncio.sleep(wait_time)


def _escape_lucene_phrase(value: str) -> str:
    """Escapa barras invertidas y comillas dobles dentro de una frase Lucene."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _sanitize_lucene_word(word: str) -> str:
    """Escapa caracteres especiales Lucene en una palabra individual."""
    # Escapar caracteres de sintaxis Lucene si aparecen dentro de un término suelto
    return re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", word)


class BOEHTTPClient:
    """
    Cliente HTTP asíncrono para la API del BOE.

    Maneja automáticamente:
    - Reintentos con backoff exponencial y jitter (red, 5xx y 429)
    - Caché TTL en memoria opcional para reducir peticiones repetidas
    - Rate limiting configurable para respetar la API pública del BOE
    - Timeouts configurables y cabeceras apropiadas
    - Parseo y normalización de respuestas XML/JSON
    """

    # URLs base de la API del BOE
    BASE_URL = "https://www.boe.es/datosabiertos/api"

    # Endpoints específicos
    ENDPOINTS = {
        "legislation": "/legislacion-consolidada",
        "boe_summary": "/boe/sumario",
        "borme_summary": "/borme/sumario",
        "auxiliary": "/datos-auxiliares",
    }

    # Configuración por defecto
    DEFAULT_TIMEOUT = 30.0
    DEFAULT_MAX_RETRIES = 3
    DEFAULT_RETRY_DELAY = 1.0

    # TTLs de caché (en segundos)
    TTL_AUXILIARY = 86_400.0        # 24 horas (tablas de códigos casi estáticas)
    TTL_LAW_DATA = 1_800.0          # 30 minutos (metadatos, texto XML, bloques)
    TTL_HISTORICAL_SUMMARY = 86_400.0  # 24 horas (sumarios pasados son inmutables)
    TTL_TODAY_SUMMARY = 600.0       # 10 minutos (sumario del día en curso)
    TTL_SEARCH = 300.0              # 5 minutos (búsquedas)

    def __init__(
        self,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_delay: float = DEFAULT_RETRY_DELAY,
        user_agent: Optional[str] = None,
        enable_cache: bool = True,
        cache_max_size: int = 512,
        rate_limit_requests: Optional[int] = None,
        rate_limit_window: float = 60.0,
    ) -> None:
        """
        Inicializa el cliente HTTP.

        Args:
            timeout: Timeout en segundos para las peticiones
            max_retries: Número máximo de reintentos
            retry_delay: Delay base entre reintentos en segundos
            user_agent: User-Agent personalizado
            enable_cache: Activar caché TTL en memoria (default: True)
            cache_max_size: Número máximo de entradas cacheadas
            rate_limit_requests: Máximo de peticiones por ventana (None o 0 = sin límite)
            rate_limit_window: Duración de la ventana de rate limit en segundos
        """
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.enable_cache = enable_cache

        # Headers por defecto
        self.default_headers = {
            "User-Agent": user_agent or self._get_default_user_agent(),
            "Accept": "application/json",  # Por defecto JSON
            "Accept-Charset": "utf-8",
            "Accept-Encoding": "gzip, deflate",
        }

        # Caché y limitador de tasa
        self._cache = _TTLCache(max_size=cache_max_size)
        self._rate_limiter: Optional[_RateLimiter] = (
            _RateLimiter(rate_limit_requests, rate_limit_window)
            if rate_limit_requests and rate_limit_requests > 0
            else None
        )

        # Cliente HTTP reutilizable
        self._client: Optional[httpx.AsyncClient] = None

    def _get_default_user_agent(self) -> str:
        """Genera un User-Agent por defecto."""
        return "MCP-BOE/0.1.0 (https://github.com/ComputingVictor/MCP-BOE)"

    def clear_cache(self) -> None:
        """Vacía la caché en memoria del cliente."""
        self._cache.clear()

    async def __aenter__(self) -> "BOEHTTPClient":
        """Entrada del context manager."""
        await self._ensure_client()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Salida del context manager."""
        await self.close()

    async def _ensure_client(self) -> None:
        """Asegura que el cliente HTTP esté inicializado."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout),
                headers=self.default_headers,
                follow_redirects=True,
                limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
            )

    async def close(self) -> None:
        """Cierra el cliente HTTP."""
        if self._client:
            await self._client.aclose()
            self._client = None

    def _compute_backoff(self, attempt: int, retry_after: Optional[str] = None) -> float:
        """Calcula la espera con Retry-After o backoff exponencial + jitter."""
        if retry_after:
            try:
                parsed = float(retry_after)
                if parsed >= 0:
                    return min(parsed, 15.0)
            except ValueError:
                pass
        base = self.retry_delay * (2**attempt)
        jitter = random.uniform(0.0, self.retry_delay * 0.5)
        return float(base + jitter)

    async def _make_request(
        self,
        method: str,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        **kwargs: Any,
    ) -> Response:
        """
        Realiza una petición HTTP con reintentos y rate limiting opcional.

        Reintenta ante errores de red, timeouts, HTTP 429 y errores 5xx.
        """
        await self._ensure_client()
        assert self._client is not None

        request_headers = self.default_headers.copy()
        if headers:
            request_headers.update(headers)

        last_exception: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            if self._rate_limiter is not None:
                await self._rate_limiter.acquire()

            try:
                logger.debug(f"Intento {attempt + 1}/{self.max_retries + 1}: {method} {url}")

                response = await self._client.request(
                    method=method,
                    url=url,
                    params=params,
                    headers=request_headers,
                    **kwargs,
                )

                logger.debug(f"Respuesta: {response.status_code} para {url}")

                response.raise_for_status()
                return response

            except (RequestError, TimeoutException) as e:
                last_exception = e
                logger.warning(f"Error de red en intento {attempt + 1}: {e}")

                if attempt < self.max_retries:
                    await asyncio.sleep(self._compute_backoff(attempt))

            except HTTPStatusError as e:
                status_code = e.response.status_code
                # Reintentar en 429 (Too Many Requests) y errores de servidor (5xx)
                if (status_code == 429 or status_code >= 500) and attempt < self.max_retries:
                    last_exception = e
                    retry_after = e.response.headers.get("Retry-After")
                    delay = self._compute_backoff(attempt, retry_after=retry_after)
                    logger.warning(
                        f"Error HTTP {status_code} en intento {attempt + 1}, "
                        f"reintentando en {delay:.2f}s..."
                    )
                    await asyncio.sleep(delay)
                    continue
                logger.error(f"Error HTTP {status_code}: {e}")
                raise APIError(
                    codigo=status_code,
                    mensaje=f"Error HTTP {status_code}",
                    detalles=str(e),
                )

        raise APIError(
            codigo=500,
            mensaje="Error de conexión después de varios reintentos",
            detalles=str(last_exception),
        )

    async def get(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        accept_format: str = "application/json",
    ) -> Dict[str, Any]:
        """Realiza una petición GET a la API del BOE."""
        url = f"{self.BASE_URL}{endpoint}"
        headers = {"Accept": accept_format}

        response = await self._make_request(
            method="GET",
            url=url,
            params=params,
            headers=headers,
        )

        return await self._parse_response(response, accept_format)

    async def _parse_response(
        self,
        response: Response,
        accept_format: str,
    ) -> Dict[str, Any]:
        """Parsea la respuesta según el formato solicitado."""
        content = response.text

        if accept_format == "application/json":
            try:
                parsed: Dict[str, Any] = json.loads(content)
                return parsed
            except json.JSONDecodeError as e:
                raise APIError(
                    codigo=500,
                    mensaje="Error parseando respuesta JSON de la API",
                    detalles=str(e),
                )

        elif accept_format == "application/xml":
            from lxml import etree

            try:
                root = etree.fromstring(content.encode("utf-8"))
                xml_data = self._xml_to_dict(root)
                return xml_data if isinstance(xml_data, dict) else {"data": xml_data}
            except etree.XMLSyntaxError as e:
                raise APIError(
                    codigo=500,
                    mensaje="Error parseando respuesta XML de la API",
                    detalles=str(e),
                )

        else:
            raise APIError(
                codigo=400,
                mensaje=f"Formato no soportado: {accept_format}",
            )

    def _xml_to_dict(self, element: Any) -> Any:
        """Convierte un elemento XML a diccionario."""
        result: Dict[str, Any] = {}

        if element.attrib:
            for key, value in element.attrib.items():
                result[f"@{key}"] = value

        children = list(element)
        if children:
            child_dict: Dict[str, Any] = {}
            for child in children:
                child_data = self._xml_to_dict(child)
                tag = child.tag

                if tag in child_dict:
                    if not isinstance(child_dict[tag], list):
                        child_dict[tag] = [child_dict[tag]]
                    child_dict[tag].append(child_data)
                else:
                    child_dict[tag] = child_data

            if element.text and element.text.strip():
                child_dict["text"] = element.text.strip()

            result.update(child_dict)
            return result

        if result:
            if element.text and element.text.strip():
                result["text"] = element.text.strip()
            return result

        return element.text.strip() if element.text else ""

    # ========================================================================
    # MÉTODOS ESPECÍFICOS PARA CADA ENDPOINT
    # ========================================================================

    async def search_legislation(
        self,
        query: Optional[str] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        offset: int = 0,
        limit: int = 50,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Busca en la legislación consolidada."""
        params: Dict[str, Any] = {
            "offset": offset,
            "limit": limit,
        }

        if query:
            params["query"] = query
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date

        params.update(kwargs)

        cache_key = f"search:{json.dumps(params, sort_keys=True, default=str)}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        result = await self.get(
            endpoint=self.ENDPOINTS["legislation"],
            params=params,
        )
        if self.enable_cache:
            self._cache.set(cache_key, result, self.TTL_SEARCH)
        return result

    async def get_law_by_id(
        self,
        law_id: str,
        section: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Obtiene una norma específica por su ID."""
        cache_key = f"law:{law_id}:{section or ''}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        endpoint = f"{self.ENDPOINTS['legislation']}/id/{law_id}"

        if section:
            endpoint += f"/{section}"

        # /texto, /texto/bloque/<id> y /metadata-eli solo funcionan con XML; el resto responde JSON
        if section == "texto":
            result = await self._get_law_texto(endpoint)
        elif section and section.startswith("texto/bloque/"):
            result = await self._get_law_bloque(endpoint)
        elif section == "metadata-eli":
            result = await self.get(endpoint=endpoint, accept_format="application/xml")
        else:
            response = await self.get(endpoint=endpoint)
            # La API devuelve data como lista con un elemento; normalizamos a dict
            # para que todos los tools puedan hacer response['data'].get(...) sin cambios.
            if isinstance(response.get("data"), list) and response["data"]:
                response = {**response, "data": response["data"][0]}
            if section == "analisis" and isinstance(response.get("data"), dict):
                response = {**response, "data": self._normalize_analysis_data(response["data"])}
            result = response

        if self.enable_cache:
            self._cache.set(cache_key, result, self.TTL_LAW_DATA)
        return result

    @staticmethod
    def _unwrap_boe_list(raw: Any, inner_key: str) -> list[Any]:
        """Desenvuelve las listas anidadas que devuelve /analisis en JSON del BOE.

        La API JSON real del BOE envuelve colecciones XML en objetos intermedios, p. ej.:
        - materias: [{"materia": {"codigo": "...", "texto": "..."}}]
        - referencias.posteriores: [{"posterior": [{...}, {...}]}]
        También acepta listas ya planas [{...}, ...] sin modificarlas.
        """
        if not raw:
            return []
        if isinstance(raw, dict):
            if inner_key in raw:
                val = raw[inner_key]
                return val if isinstance(val, list) else [val]
            return [raw]
        if not isinstance(raw, list):
            return [raw]

        items: list[Any] = []
        for entry in raw:
            if isinstance(entry, dict) and inner_key in entry:
                inner = entry[inner_key]
                if isinstance(inner, list):
                    items.extend(inner)
                elif inner is not None:
                    items.append(inner)
            else:
                items.append(entry)
        return items

    def _normalize_analysis_data(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Normaliza /analisis del BOE a listas planas de materias, notas y referencias."""
        normalized = dict(data)

        if "materias" in normalized:
            normalized["materias"] = self._unwrap_boe_list(normalized["materias"], "materia")
        if "notas" in normalized:
            normalized["notas"] = self._unwrap_boe_list(normalized["notas"], "nota")

        referencias = normalized.get("referencias")
        if isinstance(referencias, dict):
            ref_norm = dict(referencias)
            if "anteriores" in ref_norm:
                ref_norm["anteriores"] = self._unwrap_boe_list(ref_norm["anteriores"], "anterior")
            if "posteriores" in ref_norm:
                ref_norm["posteriores"] = self._unwrap_boe_list(ref_norm["posteriores"], "posterior")
            normalized["referencias"] = ref_norm

        return normalized

    async def _get_law_texto(self, endpoint: str) -> Dict[str, Any]:
        """Obtiene y normaliza el texto de una norma desde XML.

        El endpoint /texto solo acepta application/xml. Esta función descarga
        el XML, lo parsea con lxml y lo normaliza al mismo formato dict que
        usan los tools (data.texto → lista de bloques con id, tipo, titulo,
        versiones[]{id_norma, fecha_vigencia, contenido_html}).
        """
        from lxml import etree

        url = f"{self.BASE_URL}{endpoint}"
        response = await self._make_request(
            method="GET",
            url=url,
            headers={"Accept": "application/xml"},
        )

        try:
            root = etree.fromstring(response.text.encode("utf-8"))
        except etree.XMLSyntaxError as e:
            raise APIError(codigo=500, mensaje=f"Error parseando XML de /texto: {e}")

        bloques = []
        for bloque_el in root.findall(".//texto/bloque"):
            bloque_id = bloque_el.get("id", "")
            bloque_tipo = bloque_el.get("tipo", "")

            titulo = (bloque_el.get("titulo") or "").strip()
            if not titulo:
                titulo_el = bloque_el.find("titulo")
                titulo = (
                    titulo_el.text.strip()
                    if titulo_el is not None and titulo_el.text
                    else ""
                )

            versiones = []
            for ver_el in bloque_el.findall("version"):
                partes_html = []
                for child in ver_el:
                    try:
                        partes_html.append(
                            etree.tostring(child, encoding="unicode", with_tail=True)
                        )
                    except Exception:
                        pass
                contenido_html = "".join(partes_html)
                versiones.append(
                    {
                        "id_norma": ver_el.get("id_norma", ""),
                        "fecha_publicacion": ver_el.get("fecha_publicacion", ""),
                        "fecha_vigencia": ver_el.get("fecha_vigencia", ""),
                        "contenido_html": contenido_html,
                    }
                )

            # Más reciente primero para consumidores que leen versiones[0]
            versiones.sort(
                key=lambda v: v.get("fecha_vigencia") or v.get("fecha_publicacion") or "",
                reverse=True,
            )

            bloques.append(
                {
                    "id": bloque_id,
                    "tipo": bloque_tipo,
                    "titulo": titulo,
                    "versiones": versiones,
                }
            )

        return {"data": {"texto": bloques}}

    async def _get_law_bloque(self, endpoint: str) -> Dict[str, Any]:
        """Obtiene un bloque suelto (/texto/bloque/<id>) desde XML.

        Las versiones se devuelven de más reciente a más antigua, porque el
        formateador toma version[0] como "versión actual".
        """
        from lxml import etree

        url = f"{self.BASE_URL}{endpoint}"
        response = await self._make_request(
            method="GET",
            url=url,
            headers={"Accept": "application/xml"},
        )

        try:
            root = etree.fromstring(response.text.encode("utf-8"))
        except etree.XMLSyntaxError as e:
            raise APIError(codigo=500, mensaje=f"Error parseando XML de /texto/bloque: {e}")

        bloque_el = root.find(".//data/bloque")
        if bloque_el is None:
            bloque_el = root.find(".//bloque")
        if bloque_el is None:
            return {"data": {}}

        versiones = []
        for ver_el in bloque_el.findall("version"):
            partes_html = []
            for child in ver_el:
                try:
                    partes_html.append(
                        etree.tostring(child, encoding="unicode", with_tail=True)
                    )
                except Exception:
                    pass
            versiones.append(
                {
                    "id_norma": ver_el.get("id_norma", ""),
                    "fecha_publicacion": ver_el.get("fecha_publicacion", ""),
                    "fecha_vigencia": ver_el.get("fecha_vigencia", ""),
                    "contenido_html": "".join(partes_html),
                }
            )

        versiones.sort(
            key=lambda v: v.get("fecha_vigencia") or v.get("fecha_publicacion") or "",
            reverse=True,
        )

        return {
            "data": {
                "bloque": {
                    "id": bloque_el.get("id", ""),
                    "tipo": bloque_el.get("tipo", ""),
                    "titulo": bloque_el.get("titulo", ""),
                    "version": versiones,
                }
            }
        }

    async def get_diario_document_xml(self, boe_id: str) -> Dict[str, Any]:
        """Obtiene metadatos y texto HTML de cualquier documento del Diario BOE vía xml.php.

        Sirve como fallback para disposiciones que NO están en Legislación Consolidada
        (p. ej. decretos de convocatoria electoral, nombramientos, ceses, resoluciones
        puntuales o anuncios).
        """
        from lxml import etree

        clean_id = boe_id.strip().upper()
        if not re.match(r"^(BOE|BORME)-[A-Z]-\d{4}-\d{1,5}$", clean_id):
            raise ValueError(f"Identificador BOE inválido: {boe_id}")

        cache_key = f"diario_xml:{clean_id}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        url = f"https://www.boe.es/diario_boe/xml.php?id={clean_id}"
        response = await self._make_request(
            method="GET",
            url=url,
            headers={"Accept": "application/xml, text/xml;q=0.9"},
        )

        try:
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            root = etree.fromstring(response.text.encode("utf-8"), parser=parser)
        except etree.XMLSyntaxError as e:
            raise APIError(codigo=500, mensaje=f"Error parseando XML del Diario BOE: {e}")

        metadatos_el = root.find("metadatos")
        if metadatos_el is None:
            metadatos_el = root.find(".//metadatos")
        if metadatos_el is None or root.find("error") is not None:
            raise APIError(codigo=404, mensaje=f"Documento {clean_id} no encontrado en Diario BOE")

        def _text(tag: str) -> str:
            val = metadatos_el.findtext(tag)
            return val.strip() if val else ""

        metadatos = {
            "identificador": _text("identificador") or clean_id,
            "titulo": _text("titulo"),
            "departamento": _text("departamento"),
            "rango": _text("rango"),
            "fecha_disposicion": _text("fecha_disposicion"),
            "numero_oficial": _text("numero_oficial"),
            "fecha_publicacion": _text("fecha_publicacion"),
            "diario": _text("diario") or "Boletín Oficial del Estado",
            "diario_numero": _text("diario_numero"),
            "seccion": _text("seccion"),
            "pagina_inicial": _text("pagina_inicial"),
            "pagina_final": _text("pagina_final"),
            "url_pdf": _text("url_pdf"),
            "url_html": f"https://www.boe.es/diario_boe/txt.php?id={clean_id}",
            "url_xml": url,
            "fecha_actualizacion": (root.get("fecha_actualizacion") or "").strip(),
        }

        texto_el = root.find("texto")
        partes_html: list[str] = []
        if texto_el is not None:
            for child in texto_el:
                try:
                    partes_html.append(etree.tostring(child, encoding="unicode", with_tail=True))
                except Exception:
                    pass

        result = {
            "data": {
                "metadatos": metadatos,
                "texto_html": "".join(partes_html),
            }
        }
        if self.enable_cache:
            self._cache.set(cache_key, result, self.TTL_LAW_DATA)
        return result

    def _summary_ttl(self, date: str) -> float:
        """TTL más largo para fechas pasadas (inmutables) que para hoy."""
        today_str = datetime.now().strftime("%Y%m%d")
        return self.TTL_HISTORICAL_SUMMARY if date < today_str else self.TTL_TODAY_SUMMARY

    async def get_boe_summary(self, date: str) -> Dict[str, Any]:
        """Obtiene el sumario del BOE para una fecha (AAAAMMDD)."""
        cache_key = f"boe_summary:{date}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        endpoint = f"{self.ENDPOINTS['boe_summary']}/{date}"
        result = await self.get(endpoint=endpoint)
        if self.enable_cache:
            self._cache.set(cache_key, result, self._summary_ttl(date))
        return result

    async def get_borme_summary(self, date: str) -> Dict[str, Any]:
        """Obtiene el sumario del BORME para una fecha (AAAAMMDD)."""
        cache_key = f"borme_summary:{date}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        endpoint = f"{self.ENDPOINTS['borme_summary']}/{date}"
        result = await self.get(endpoint=endpoint)
        if self.enable_cache:
            self._cache.set(cache_key, result, self._summary_ttl(date))
        return result

    async def get_auxiliary_table(self, table_name: str) -> Dict[str, Any]:
        """Obtiene una tabla auxiliar normalizada."""
        cache_key = f"aux:{table_name}"
        if self.enable_cache:
            hit, cached = self._cache.get(cache_key)
            if hit:
                return cached

        endpoint = f"{self.ENDPOINTS['auxiliary']}/{table_name}"
        raw_data = await self.get(endpoint=endpoint)

        result = self._normalize_auxiliary_table(table_name, raw_data)
        if self.enable_cache:
            self._cache.set(cache_key, result, self.TTL_AUXILIARY)
        return result

    def _normalize_auxiliary_table(
        self, table_name: str, raw_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Normaliza los formatos JSON/XML de tablas auxiliares al esquema estándar."""
        if isinstance(raw_data, dict) and "data" not in raw_data:
            entradas = [
                {
                    "codigo": str(k),
                    "descripcion": str(v).strip(),
                    "activo": True,
                }
                for k, v in raw_data.items()
            ]
            return {
                "data": {
                    "nombre": table_name,
                    "descripcion": f"Tabla de {table_name}",
                    "entradas": entradas,
                    "total_entradas": len(entradas),
                }
            }

        if isinstance(raw_data, dict) and "data" in raw_data:
            data_sec = raw_data["data"]
            if (
                isinstance(data_sec, dict)
                and "item" not in data_sec
                and "entradas" not in data_sec
                and data_sec
                and all(isinstance(v, str) for v in data_sec.values())
            ):
                entradas = [
                    {"codigo": str(k), "descripcion": str(v).strip(), "activo": True}
                    for k, v in data_sec.items()
                ]
                return {
                    "data": {
                        "nombre": table_name,
                        "descripcion": f"Tabla de {table_name}",
                        "entradas": entradas,
                        "total_entradas": len(entradas),
                    }
                }
            if isinstance(data_sec, dict) and "item" in data_sec and "entradas" not in data_sec:
                items = data_sec["item"]
                if not isinstance(items, list):
                    items = [items]
                entradas = []
                for item in items:
                    if isinstance(item, dict):
                        entradas.append(
                            {
                                "codigo": str(item.get("codigo", "")),
                                "descripcion": str(item.get("descripcion", "")).strip(),
                                "activo": item.get("activo", True) if "activo" in item else True,
                            }
                        )
                data_sec["entradas"] = entradas
                data_sec["total_entradas"] = len(entradas)

        return raw_data

    # ========================================================================
    # MÉTODOS DE CONVENIENCIA
    # ========================================================================

    async def health_check(self) -> bool:
        """Verifica si la API del BOE está disponible."""
        try:
            await self.search_legislation(limit=1)
            return True
        except APIError:
            return False

    def build_search_query(
        self,
        text: Optional[str] = None,
        title: Optional[str] = None,
        department: Optional[str] = None,
        legal_range: Optional[str] = None,
        matter: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        text_mode: str = "title_phrase",
    ) -> str:
        """Construye una consulta de búsqueda estructurada para la API del BOE."""
        query_parts = []

        if text:
            terms = text.strip()
            escaped = _escape_lucene_phrase(terms)
            if text_mode == "fulltext":
                query_parts.append(f'(titulo:"{escaped}" OR texto:"{escaped}")')
            elif text_mode == "title_words":
                words = " AND ".join(
                    _sanitize_lucene_word(w) for w in terms.split() if w
                )
                query_parts.append(f"titulo:({words})")
            else:  # "title_phrase" — el escalón por defecto
                query_parts.append(f'titulo:"{escaped}"')
        if title:
            escaped_title = _escape_lucene_phrase(title.strip())
            query_parts.append(f'titulo:"{escaped_title}"')
        if department:
            query_parts.append(f"departamento@codigo:{department}")
        if legal_range:
            query_parts.append(f"rango@codigo:{legal_range}")
        if matter:
            query_parts.append(f"materia@codigo:{matter}")

        query_string = " AND ".join(query_parts) if query_parts else ""

        query_json: Dict[str, Any] = {
            "query": {
                "query_string": {"query": query_string},
            }
        }

        if date_from or date_to:
            date_range: Dict[str, str] = {}
            if date_from:
                date_range["gte"] = date_from
            if date_to:
                date_range["lte"] = date_to
            query_json["query"]["range"] = {
                "fecha_publicacion": date_range,
            }

        return json.dumps(query_json, ensure_ascii=False)


# ============================================================================
# FUNCIÓN DE CONVENIENCIA
# ============================================================================


async def create_boe_client(**kwargs: Any) -> BOEHTTPClient:
    """Crea y configura un cliente BOE."""
    client = BOEHTTPClient(**kwargs)
    await client._ensure_client()
    return client
