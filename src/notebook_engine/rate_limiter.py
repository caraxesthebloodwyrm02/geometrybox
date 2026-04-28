from __future__ import annotations

import time
from dataclasses import dataclass, field

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from notebook_engine.errors import ErrorDetail, RateLimitError, _envelope


@dataclass
class RateLimitConfig:
    max_requests: int = 60
    window_seconds: int = 60
    skip_paths: frozenset[str] = field(default_factory=lambda: frozenset({"/api/health", "/api/health/dashboard"}))


def _client_id(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    x_real_ip = request.headers.get("X-Real-IP")
    if x_real_ip:
        return x_real_ip
    if request.client:
        return request.client.host
    return "unknown"


class RateLimitMiddleware:
    """ASGI middleware that rate-limits by client IP using Redis INCR windows.

    Must be installed *before* RequestIDMiddleware so the request_id is
    available on the scope when a 429 envelope is generated.
    """

    def __init__(self, app, *, fastapi_app: FastAPI, config: RateLimitConfig | None = None) -> None:
        self._inner = app
        self._fastapi = fastapi_app
        self._cfg = config or RateLimitConfig()

    @property
    def _redis(self):
        return self._fastapi.state.redis

    def _has_redis(self) -> bool:
        return hasattr(self._fastapi.state, "redis")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self._has_redis():
            await self._inner(scope, receive, send)
            return

        request = Request(scope, receive)
        if request.url.path in self._cfg.skip_paths:
            await self._inner(scope, receive, send)
            return

        client = _client_id(request)
        window = int(time.time() / self._cfg.window_seconds)
        key = f"rl:{client}:{window}"

        count = await self._redis.incr(key)
        if count == 1:
            await self._redis.expire(key, self._cfg.window_seconds + 1)

        remaining = max(0, self._cfg.max_requests - count)
        reset = (window + 1) * self._cfg.window_seconds

        if count > self._cfg.max_requests:
            retry_after = max(1, reset - int(time.time()))
            err = RateLimitError(retry_after=retry_after)
            response = JSONResponse(
                status_code=429,
                content=_envelope(
                    request,
                    ErrorDetail(
                        code=err.error_code,
                        message=err.message,
                        retry=err.retry,
                        retry_after=err.retry_after,
                    ),
                ),
                headers={
                    "Retry-After": str(err.retry_after),
                    "X-RateLimit-Limit": str(self._cfg.max_requests),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset),
                },
            )
            await response(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"x-ratelimit-limit", str(self._cfg.max_requests).encode()),
                        (b"x-ratelimit-remaining", str(remaining).encode()),
                        (b"x-ratelimit-reset", str(reset).encode()),
                    ]
                )
                message["headers"] = headers
            await send(message)

        await self._inner(scope, receive, send_with_headers)


def install_rate_limiter(app: FastAPI, *, config: RateLimitConfig | None = None) -> None:
    app.add_middleware(RateLimitMiddleware, fastapi_app=app, config=config)
