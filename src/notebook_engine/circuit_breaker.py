from __future__ import annotations

# Redis-backed circuit breaker for upstream dependencies.
#
# pip install redis[asyncio]  (or uv add redis[asyncio])
#
# Three states:
#   CLOSED     — traffic flows; failures are counted
#   OPEN       — traffic blocked; UpstreamError raised immediately
#   HALF_OPEN  — one probe request allowed through to test recovery
import functools
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import redis.asyncio as aioredis
import structlog

from notebook_engine.errors import UpstreamError

logger = structlog.get_logger(__name__)


class State(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class BreakerConfig:
    failure_threshold: int = 5
    recovery_timeout: int = 30
    probe_limit: int = 1
    success_threshold: int = 1
    ttl: int = 300


def _key(name: str) -> str:
    return f"cb:{name}"


class CircuitBreaker:
    """Distributed circuit breaker backed by Redis. State is shared across replicas."""

    def __init__(
        self,
        name: str,
        redis: aioredis.Redis,
        config: BreakerConfig | None = None,
    ) -> None:
        self.name = name
        self._redis = redis
        self._cfg = config or BreakerConfig()

    @asynccontextmanager
    async def protect(self) -> AsyncIterator[None]:
        await self._before_call()
        try:
            yield
        except Exception as exc:
            await self._on_failure(exc)
            raise
        else:
            await self._on_success()

    def __call__(self, func: Callable) -> Callable:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            async with self.protect():
                return await func(*args, **kwargs)

        return wrapper

    async def _before_call(self) -> None:
        state, data = await self._read_state()

        if state == State.CLOSED:
            return

        if state == State.OPEN:
            opened_at = float(data.get(b"opened_at", 0) or 0)
            elapsed = time.time() - opened_at
            remaining = self._cfg.recovery_timeout - elapsed
            if remaining > 0:
                raise UpstreamError(
                    f"Circuit '{self.name}' is open — upstream unavailable. Try again in {int(remaining) + 1}s.",
                    retry_after=int(remaining) + 1,
                )
            await self._transition(State.HALF_OPEN)
            logger.info("circuit state change", circuit=self.name, state="half_open")

        if state == State.HALF_OPEN or await self._get_state() == State.HALF_OPEN:
            probes = await self._redis.hincrby(_key(self.name), "probes", 1)
            if probes > self._cfg.probe_limit:
                await self._redis.hincrby(_key(self.name), "probes", -1)
                raise UpstreamError(
                    f"Circuit '{self.name}' is recovering — please retry shortly.",
                    retry_after=5,
                )

    async def _on_success(self) -> None:
        state = await self._get_state()
        if state == State.HALF_OPEN:
            successes = await self._redis.hincrby(_key(self.name), "successes", 1)
            if successes >= self._cfg.success_threshold:
                await self._reset()
                logger.info("circuit state change", circuit=self.name, state="closed", reason="probe succeeded")
        elif state == State.CLOSED:
            await self._redis.hset(_key(self.name), "failures", 0)
            await self._redis.expire(_key(self.name), self._cfg.ttl)

    async def _on_failure(self, exc: Exception) -> None:
        state = await self._get_state()

        if state == State.HALF_OPEN:
            await self._transition(State.OPEN)
            logger.warning("circuit probe failed", circuit=self.name, error=type(exc).__name__)
            return

        failures = await self._redis.hincrby(_key(self.name), "failures", 1)
        await self._redis.expire(_key(self.name), self._cfg.ttl)
        logger.warning(
            "circuit failure counted",
            circuit=self.name,
            failures=failures,
            threshold=self._cfg.failure_threshold,
            error=str(exc),
        )

        if failures >= self._cfg.failure_threshold:
            await self._transition(State.OPEN)
            logger.error("circuit state change", circuit=self.name, state="open", failures=failures)

    async def _read_state(self) -> tuple[State, dict]:
        data = await self._redis.hgetall(_key(self.name))
        raw = data.get(b"state", b"closed")
        try:
            return State(raw.decode()), data
        except ValueError:
            return State.CLOSED, data

    async def _get_state(self) -> State:
        state, _ = await self._read_state()
        return state

    async def _transition(self, state: State) -> None:
        key = _key(self.name)
        pipe = self._redis.pipeline()
        pipe.hset(
            key,
            mapping={
                "state": state.value,
                "opened_at": time.time() if state == State.OPEN else 0,
                "failures": 0,
                "probes": 0,
                "successes": 0,
            },
        )
        pipe.expire(key, self._cfg.ttl)
        await pipe.execute()

    async def _reset(self) -> None:
        await self._transition(State.CLOSED)

    async def status(self) -> dict:
        state, data = await self._read_state()
        return {
            "name": self.name,
            "state": state.value,
            "failures": int(data.get(b"failures", 0) or 0),
            "opened_at": float(data.get(b"opened_at", 0) or 0) or None,
        }


@dataclass
class BreakerRegistry:
    """One breaker per named dependency, shared across the app via DI."""

    redis: aioredis.Redis
    _breakers: dict[str, CircuitBreaker] = field(default_factory=dict, init=False)

    def breaker(self, name: str, config: BreakerConfig | None = None) -> CircuitBreaker:
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(name, self.redis, config)
        return self._breakers[name]

    async def all_status(self) -> list[dict]:
        return [await b.status() for b in self._breakers.values()]
