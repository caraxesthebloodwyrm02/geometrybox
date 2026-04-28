from __future__ import annotations

from pathlib import Path
from unittest import mock

import fakeredis.aioredis
import httpx
import pytest

from notebook_engine.api import build_app
from notebook_engine.rate_limiter import RateLimitConfig, _client_id
from notebook_engine.test_doubles import make_notebook_service


class TestClientId:
    def test_x_forwarded_for(self):
        _scope = {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"10.0.0.1, 10.0.0.2")],
            "client": ("127.0.0.1", 12345),
        }
        request = mock.MagicMock(headers={"X-Forwarded-For": "10.0.0.1, 10.0.0.2"}, client=("127.0.0.1", 12345))
        assert _client_id(request) == "10.0.0.1"

    def test_x_real_ip(self):
        request = mock.MagicMock(headers={"X-Real-IP": "172.16.0.1"}, client=None)
        assert _client_id(request) == "172.16.0.1"

    def test_client_host_fallback(self):
        client_addr = mock.MagicMock()
        client_addr.host = "192.168.1.1"
        request = mock.MagicMock(headers={}, client=client_addr)
        assert _client_id(request) == "192.168.1.1"

    def test_unknown_fallback(self):
        request = mock.MagicMock(headers={}, client=None)
        assert _client_id(request) == "unknown"


@pytest.fixture
async def env(tmp_path: Path):
    cfg = RateLimitConfig(max_requests=3, window_seconds=60, skip_paths=frozenset())
    fake_redis = fakeredis.aioredis.FakeRedis()
    with mock.patch("redis.asyncio.from_url", return_value=fake_redis):
        app = build_app(
            service=make_notebook_service(tmp_path),
            redis_url="redis://fake:6379/0",
            rate_limit=cfg,
        )
        scope = {"type": "lifespan"}

        async def receive():
            return {"type": "lifespan.startup"}

        async def send(msg):
            pass

        await app(scope, receive, send)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield app, cfg, client

    with mock.patch("redis.asyncio.from_url", return_value=fake_redis):

        async def shutdown_receive():
            return {"type": "lifespan.shutdown"}

        async def shutdown_send(msg):
            pass

        await app(scope, shutdown_receive, shutdown_send)


class TestRateLimiterIntegration:
    @pytest.mark.anyio
    async def test_allows_requests_within_limit(self, env):
        _app, _cfg, client = env
        for i in range(3):
            res = await client.get("/api/health")
            assert res.status_code == 200, f"request {i + 1} should succeed"

    @pytest.mark.anyio
    async def test_blocks_after_limit_exceeded(self, env):
        _app, cfg, client = env
        for i in range(3):
            res = await client.get("/api/manifest")
            assert res.status_code == 200, f"request {i + 1} should succeed"

        res = await client.get("/api/manifest")
        assert res.status_code == 429

    @pytest.mark.anyio
    async def test_429_returns_envelope_with_headers(self, env):
        _app, cfg, client = env
        for _ in range(3):
            await client.get("/api/manifest")

        res = await client.get("/api/manifest")
        assert res.status_code == 429
        body = res.json()
        assert "request_id" in body
        assert body["error"]["code"] == "rate_limited"
        assert body["error"]["retry"] is True
        assert body["error"]["retry_after"] > 0
        assert res.headers.get("retry-after")
        assert res.headers.get("x-ratelimit-limit") == "3"
        assert res.headers.get("x-ratelimit-remaining") == "0"

    @pytest.mark.anyio
    async def test_successful_requests_have_rate_limit_headers(self, env):
        _app, cfg, client = env
        res = await client.get("/api/manifest")
        assert res.status_code == 200
        assert res.headers.get("x-ratelimit-limit") == "3"
        assert res.headers.get("x-ratelimit-remaining") == "2"

    @pytest.mark.anyio
    async def test_skip_paths_exempt(self, tmp_path: Path):
        # Build an app with default skip_paths (which exempts /api/health)
        cfg = RateLimitConfig(max_requests=2)
        fake_redis = fakeredis.aioredis.FakeRedis()
        with mock.patch("redis.asyncio.from_url", return_value=fake_redis):
            app = build_app(
                service=make_notebook_service(tmp_path),
                redis_url="redis://fake:6379/0",
                rate_limit=cfg,
            )
            scope = {"type": "lifespan"}

            async def receive():
                return {"type": "lifespan.startup"}

            async def send(msg):
                pass

            await app(scope, receive, send)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for _ in range(10):
                res = await client.get("/api/health")
                assert res.status_code == 200


class TestRateLimiterNoopWithoutRedis:
    @pytest.mark.anyio
    async def test_all_requests_pass(self, tmp_path: Path):
        app = build_app(
            service=make_notebook_service(tmp_path),
            rate_limit=RateLimitConfig(max_requests=1),
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for _ in range(10):
                res = await client.get("/api/manifest")
                assert res.status_code == 200
