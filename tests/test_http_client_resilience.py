"""
Tests unitarios para caché TTL, rate limiting, reintentos (429/5xx) y
escapado de consultas Lucene en BOEHTTPClient.
"""

import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from mcp_boe.models.boe_models import APIError
from mcp_boe.utils.http_client import BOEHTTPClient, _RateLimiter, _TTLCache


# ---------------------------------------------------------------------------
# Caché TTL
# ---------------------------------------------------------------------------

def test_ttl_cache_expiration_and_eviction():
    cache = _TTLCache(max_size=2)
    cache.set("k1", "v1", ttl=60.0)
    cache.set("k2", "v2", ttl=60.0)
    assert cache.get("k1") == (True, "v1")

    # k2 es el menos recientemente usado porque acabamos de leer k1
    cache.set("k3", "v3", ttl=60.0)
    assert cache.get("k2") == (False, None)
    assert cache.get("k1") == (True, "v1")
    assert cache.get("k3") == (True, "v3")

    # Expiración inmediata
    cache.set("short", "val", ttl=0.001)
    time.sleep(0.01)
    assert cache.get("short") == (False, None)


@pytest.mark.asyncio
async def test_client_caches_auxiliary_tables_and_laws():
    client = BOEHTTPClient(enable_cache=True)
    calls = 0

    async def fake_get(endpoint, params=None, accept_format="application/json"):
        nonlocal calls
        calls += 1
        if "datos-auxiliares" in endpoint:
            return {"data": {"7723": "Jefatura del Estado"}}
        return {"data": {"identificador": "BOE-A-2015-10566"}}

    client.get = AsyncMock(side_effect=fake_get)

    res1 = await client.get_auxiliary_table("departamentos")
    res2 = await client.get_auxiliary_table("departamentos")
    assert res1 == res2
    assert calls == 1

    # Tras limpiar caché debe volver a consultar
    client.clear_cache()
    await client.get_auxiliary_table("departamentos")
    assert calls == 2

    # Ley cacheada
    await client.get_law_by_id("BOE-A-2015-10566", "metadatos")
    await client.get_law_by_id("BOE-A-2015-10566", "metadatos")
    assert calls == 3


@pytest.mark.asyncio
async def test_client_respects_enable_cache_false():
    client = BOEHTTPClient(enable_cache=False)
    client.get = AsyncMock(return_value={"data": {"7723": "Jefatura del Estado"}})

    await client.get_auxiliary_table("departamentos")
    await client.get_auxiliary_table("departamentos")
    assert client.get.await_count == 2


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rate_limiter_enforces_window():
    limiter = _RateLimiter(max_requests=2, window_seconds=0.05)
    t0 = time.monotonic()
    await limiter.acquire()
    await limiter.acquire()
    await limiter.acquire()  # Esta 3ª llamada debe esperar a que expire la ventana
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.04


# ---------------------------------------------------------------------------
# Reintentos en 429 y 5xx (y no en 404)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_retry_on_429_with_retry_after(monkeypatch):
    client = BOEHTTPClient(max_retries=2, retry_delay=0.01)
    attempts = 0
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr("asyncio.sleep", fake_sleep)

    req = httpx.Request("GET", "https://www.boe.es/datosabiertos/api/test")

    class FakeAsyncClient:
        async def request(self, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "0.5"}, request=req)
            return httpx.Response(200, json={"ok": True}, request=req)

        async def aclose(self):
            pass

    client._client = FakeAsyncClient()
    resp = await client._make_request("GET", "https://www.boe.es/datosabiertos/api/test")
    assert resp.status_code == 200
    assert attempts == 2
    assert slept == [0.5]


@pytest.mark.asyncio
async def test_no_retry_on_404():
    client = BOEHTTPClient(max_retries=2, retry_delay=0.01)
    attempts = 0
    req = httpx.Request("GET", "https://www.boe.es/datosabiertos/api/test")

    class FakeAsyncClient:
        async def request(self, **kwargs):
            nonlocal attempts
            attempts += 1
            return httpx.Response(404, request=req)

        async def aclose(self):
            pass

    client._client = FakeAsyncClient()
    with pytest.raises(APIError) as exc:
        await client._make_request("GET", "https://www.boe.es/datosabiertos/api/test")
    assert exc.value.codigo == 404
    assert attempts == 1


@pytest.mark.asyncio
async def test_retry_on_503_then_succeed(monkeypatch):
    client = BOEHTTPClient(max_retries=2, retry_delay=0.01)
    attempts = 0
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    req = httpx.Request("GET", "https://www.boe.es/datosabiertos/api/test")

    class FakeAsyncClient:
        async def request(self, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts < 2:
                return httpx.Response(503, request=req)
            return httpx.Response(200, json={"ok": True}, request=req)

        async def aclose(self):
            pass

    client._client = FakeAsyncClient()
    resp = await client._make_request("GET", "https://www.boe.es/datosabiertos/api/test")
    assert resp.status_code == 200
    assert attempts == 2


# ---------------------------------------------------------------------------
# Escapado de consultas Lucene
# ---------------------------------------------------------------------------

def test_build_search_query_escapes_quotes_and_backslashes():
    client = BOEHTTPClient()
    raw = client.build_search_query(text='ley "especial" \\ prueba')
    parsed = json.loads(raw)
    assert parsed["query"]["query_string"]["query"] == 'titulo:"ley \\"especial\\" \\\\ prueba"'


def test_build_search_query_escapes_title_and_special_words():
    client = BOEHTTPClient()
    raw_title = client.build_search_query(title='Real Decreto "marco"')
    assert json.loads(raw_title)["query"]["query_string"]["query"] == 'titulo:"Real Decreto \\"marco\\""'

    raw_words = client.build_search_query(text="impuesto (renta)", text_mode="title_words")
    assert json.loads(raw_words)["query"]["query_string"]["query"] == r"titulo:(impuesto AND \(renta\))"
