from __future__ import annotations

from pathlib import Path
from unittest import mock

import fakeredis.aioredis
import httpx
import pytest

from notebook_engine.api import build_app
from notebook_engine.circuit_breaker import BreakerConfig
from notebook_engine.test_doubles import make_notebook_service


async def _send_lifespan(app, event_type: str) -> None:
    scope = {"type": "lifespan"}

    async def receive():
        return {"type": f"lifespan.{event_type}"}

    async def send(msg):
        pass

    await app(scope, receive, send)


@pytest.fixture
async def env(tmp_path: Path):
    """Build app + client with fake Redis. Lifespan is manually triggered so
    app.state.redis and app.state.breakers are populated."""
    fake_redis = fakeredis.aioredis.FakeRedis()
    with mock.patch("redis.asyncio.from_url", return_value=fake_redis):
        app = build_app(service=make_notebook_service(tmp_path), redis_url="redis://fake:6379/0")
        await _send_lifespan(app, "startup")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield app, client

    with mock.patch("redis.asyncio.from_url", return_value=fake_redis):
        await _send_lifespan(app, "shutdown")


class TestLifespanWiring:
    @pytest.mark.anyio
    async def test_state_has_redis_and_breakers(self, env):
        app, client = env
        res = await client.get("/api/health")
        assert res.status_code == 200
        assert hasattr(app.state, "redis")
        assert hasattr(app.state, "breakers")

    @pytest.mark.anyio
    async def test_health_endpoint_works_with_redis(self, env):
        _app, client = env
        res = await client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["craftReady"] is True
        assert "request_id" not in body


class TestBreakerHttpResponses:
    @pytest.mark.anyio
    async def test_open_breaker_returns_502_envelope(self, env):
        app, client = env
        registry = app.state.breakers
        breaker = registry.breaker("test-svc", BreakerConfig(failure_threshold=2))

        for _ in range(2):
            try:
                async with breaker.protect():
                    raise RuntimeError("simulated failure")
            except RuntimeError:
                pass

        @app.get("/test/protected")
        async def protected():
            b = registry.breaker("test-svc")
            async with b.protect():
                return {"status": "ok"}

        res = await client.get("/test/protected")
        assert res.status_code == 502
        body = res.json()
        assert "request_id" in body
        assert body["error"]["code"] == "upstream_error"
        assert body["error"]["retry"] is True
        assert body["error"]["retry_after"] > 0
        assert "test-svc" in body["error"]["message"]
        assert "x-request-id" in res.headers

    @pytest.mark.anyio
    async def test_breaker_recovers_after_probe_succeeds(self, env):
        app, client = env
        registry = app.state.breakers
        breaker = registry.breaker("recovery-svc", BreakerConfig(failure_threshold=2, recovery_timeout=1))

        with mock.patch("notebook_engine.circuit_breaker.time") as mock_time:
            base_time = 1000.0
            mock_time.time.return_value = base_time

            for _ in range(2):
                try:
                    async with breaker.protect():
                        raise RuntimeError("fail")
                except RuntimeError:
                    pass

            # Advance past recovery_timeout so breaker transitions to HALF_OPEN
            mock_time.time.return_value = base_time + 10

            @app.get("/test/recovery")
            async def recovery():
                b = registry.breaker("recovery-svc")
                async with b.protect():
                    return {"status": "ok"}

            res = await client.get("/test/recovery")
            assert res.status_code == 200

        status = await breaker.status()
        assert status["state"] == "closed"


class TestGetRegistryDependency:
    @pytest.mark.anyio
    async def test_state_has_no_breakers_without_redis(self, tmp_path: Path):
        app = build_app(service=make_notebook_service(tmp_path))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            res = await c.get("/api/health")
            assert res.status_code == 200
        assert not hasattr(app.state, "breakers")
        assert not hasattr(app.state, "redis")


class TestHealthDashboard:
    @pytest.mark.anyio
    async def test_dashboard_with_redis(self, env):
        _app, client = env
        res = await client.get("/api/health/dashboard")
        assert res.status_code == 200
        body = res.json()
        assert body["service"] == "notebook-engine"
        assert body["version"] == "0.2.0"
        assert body["uptime_seconds"] >= 0
        assert body["redis"]["connected"] is True
        assert isinstance(body["breakers"], list)

    @pytest.mark.anyio
    async def test_dashboard_shows_breaker_states(self, env):
        app, client = env
        registry = app.state.breakers
        registry.breaker("svc-a")
        registry.breaker("svc-b")

        res = await client.get("/api/health/dashboard")
        assert res.status_code == 200
        body = res.json()
        assert body["redis"]["connected"] is True
        names = {b["name"] for b in body["breakers"]}
        assert names == {"svc-a", "svc-b"}
        for b in body["breakers"]:
            assert b["state"] == "closed"
            assert b["failures"] == 0
