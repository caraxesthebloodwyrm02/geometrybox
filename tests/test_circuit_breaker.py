from __future__ import annotations

import time
from unittest.mock import patch

import fakeredis.aioredis
import pytest

from notebook_engine.circuit_breaker import BreakerConfig, BreakerRegistry, CircuitBreaker, State
from notebook_engine.errors import UpstreamError

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
async def redis():
    client = fakeredis.aioredis.FakeRedis()
    yield client
    await client.aclose()


@pytest.fixture
async def breaker(redis):
    return CircuitBreaker(
        name="test-svc",
        redis=redis,
        config=BreakerConfig(
            failure_threshold=3,
            recovery_timeout=2,
            probe_limit=1,
            success_threshold=1,
            ttl=60,
        ),
    )


@pytest.fixture
async def registry(redis):
    return BreakerRegistry(redis=redis)


# ---------------------------------------------------------------------------
# State transitions — CLOSED → OPEN → HALF_OPEN → CLOSED
# ---------------------------------------------------------------------------


class TestStateTransitions:
    @pytest.mark.anyio
    async def test_starts_closed(self, breaker):
        status = await breaker.status()
        assert status["state"] == "closed"

    @pytest.mark.anyio
    async def test_opens_after_threshold_failures(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        status = await breaker.status()
        assert status["state"] == "open"
        assert status["failures"] == 0  # reset on transition

    @pytest.mark.anyio
    async def test_open_rejects_immediately(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        with pytest.raises(UpstreamError) as exc_info:
            async with breaker.protect():
                raise AssertionError("should not reach here")

        assert exc_info.value.retry is True
        assert exc_info.value.retry_after > 0

    @pytest.mark.anyio
    async def test_transitions_to_half_open_after_timeout(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        with patch("notebook_engine.circuit_breaker.time") as mock_time:
            mock_time.time.return_value = time.time() + 10

            async with breaker.protect():
                pass  # probe succeeds → CLOSED

        status = await breaker.status()
        assert status["state"] == "closed"

    @pytest.mark.anyio
    async def test_half_open_probe_failure_reopens(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        with patch("notebook_engine.circuit_breaker.time") as mock_time:
            mock_time.time.return_value = time.time() + 10

            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("still broken")

        status = await breaker.status()
        assert status["state"] == "open"


# ---------------------------------------------------------------------------
# Success resets
# ---------------------------------------------------------------------------


class TestSuccessReset:
    @pytest.mark.anyio
    async def test_success_resets_failure_count(self, breaker):
        for _ in range(2):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        async with breaker.protect():
            pass  # success

        status = await breaker.status()
        assert status["state"] == "closed"
        assert status["failures"] == 0


# ---------------------------------------------------------------------------
# UpstreamError integration — verify envelope contract fields
# ---------------------------------------------------------------------------


class TestErrorIntegration:
    @pytest.mark.anyio
    async def test_open_raises_upstream_error(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        with pytest.raises(UpstreamError) as exc_info:
            async with breaker.protect():
                pass

        err = exc_info.value
        assert err.status_code == 502
        assert err.error_code == "upstream_error"
        assert err.retry is True
        assert "test-svc" in err.message

    @pytest.mark.anyio
    async def test_retry_after_decreases_over_time(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        with pytest.raises(UpstreamError) as exc_info:
            async with breaker.protect():
                pass
        first_retry = exc_info.value.retry_after

        with patch("notebook_engine.circuit_breaker.time") as mock_time:
            mock_time.time.return_value = time.time() + 1
            with pytest.raises(UpstreamError) as exc_info2:
                async with breaker.protect():
                    pass

        assert exc_info2.value.retry_after <= first_retry


# ---------------------------------------------------------------------------
# Registry — named breaker management
# ---------------------------------------------------------------------------


class TestRegistry:
    @pytest.mark.anyio
    async def test_returns_same_instance(self, registry):
        b1 = registry.breaker("stripe")
        b2 = registry.breaker("stripe")
        assert b1 is b2

    @pytest.mark.anyio
    async def test_different_names_different_instances(self, registry):
        b1 = registry.breaker("stripe")
        b2 = registry.breaker("sendgrid")
        assert b1 is not b2
        assert b1.name == "stripe"
        assert b2.name == "sendgrid"

    @pytest.mark.anyio
    async def test_all_status(self, registry):
        registry.breaker("stripe")
        registry.breaker("sendgrid")
        statuses = await registry.all_status()
        assert len(statuses) == 2
        names = {s["name"] for s in statuses}
        assert names == {"stripe", "sendgrid"}

    @pytest.mark.anyio
    async def test_custom_config_per_breaker(self, registry):
        b1 = registry.breaker("stripe", BreakerConfig(failure_threshold=3))
        b2 = registry.breaker("sendgrid", BreakerConfig(failure_threshold=10))
        assert b1._cfg.failure_threshold == 3
        assert b2._cfg.failure_threshold == 10


# ---------------------------------------------------------------------------
# Decorator interface
# ---------------------------------------------------------------------------


class TestDecorator:
    @pytest.mark.anyio
    async def test_decorator_passes_through_on_success(self, breaker):
        @breaker
        async def my_call():
            return "ok"

        result = await my_call()
        assert result == "ok"

    @pytest.mark.anyio
    async def test_decorator_trips_after_failures(self, breaker):
        @breaker
        async def my_call():
            raise RuntimeError("boom")

        for _ in range(3):
            with pytest.raises(RuntimeError):
                await my_call()

        with pytest.raises(UpstreamError):
            await my_call()


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    @pytest.mark.anyio
    async def test_concurrent_probes_limited(self, breaker):
        for _ in range(3):
            with pytest.raises(RuntimeError):
                async with breaker.protect():
                    raise RuntimeError("boom")

        await breaker._transition(State.HALF_OPEN)
        await breaker._redis.hset("cb:test-svc", "probes", 1)

        with pytest.raises(UpstreamError) as exc_info:
            async with breaker.protect():
                pass

        assert "recovering" in exc_info.value.message.lower()

    @pytest.mark.anyio
    async def test_fresh_redis_defaults_to_closed(self, redis):
        fresh = CircuitBreaker("never-seen", redis)
        status = await fresh.status()
        assert status["state"] == "closed"
