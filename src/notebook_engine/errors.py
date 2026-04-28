from __future__ import annotations

import traceback
import uuid
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Error envelope — every error response uses this shape
# ---------------------------------------------------------------------------

class ErrorDetail(BaseModel):
    code: str
    message: str
    field: str | None = None
    retry: bool = False
    retry_after: int = 0


class ErrorEnvelope(BaseModel):
    request_id: str
    error: ErrorDetail


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------

class APIError(Exception):
    """Base for all errors that surface a structured envelope to the client."""

    status_code: int = 500
    error_code: str = "internal_error"
    message: str = "Something went wrong on our end. We've been notified."
    retry: bool = False
    retry_after: int = 0

    def __init__(
        self,
        message: str | None = None,
        *,
        field: str | None = None,
        retry_after: int | None = None,
        detail: Any = None,
    ) -> None:
        self.message = message or self.__class__.message
        self.field = field
        self.retry_after = retry_after if retry_after is not None else self.__class__.retry_after
        self._detail = detail
        super().__init__(self.message)


class ValidationError(APIError):
    status_code = 400
    error_code = "validation_error"
    message = "The request contains invalid or missing fields."
    retry = False


class AuthError(APIError):
    status_code = 401
    error_code = "unauthenticated"
    message = "You're not signed in, or your session has expired. Please log in and try again."
    retry = False


class ForbiddenError(APIError):
    status_code = 403
    error_code = "forbidden"
    message = "You don't have permission to do that."
    retry = False


class NotFoundError(APIError):
    status_code = 404
    error_code = "not_found"
    message = "We couldn't find what you were looking for."
    retry = False


class ConflictError(APIError):
    status_code = 409
    error_code = "conflict"
    message = "The request conflicts with the current state. Please refresh and try again."
    retry = False


class RateLimitError(APIError):
    status_code = 429
    error_code = "rate_limited"
    message = "You've made too many requests. Please wait a moment and try again."
    retry = True
    retry_after = 30


class UpstreamError(APIError):
    status_code = 502
    error_code = "upstream_error"
    message = "A service we depend on is having issues. Please try again shortly."
    retry = True
    retry_after = 10


class ServiceUnavailableError(APIError):
    status_code = 503
    error_code = "service_unavailable"
    message = "A required service is temporarily unavailable. Please try again shortly."
    retry = True
    retry_after = 10


class InternalError(APIError):
    status_code = 500
    error_code = "internal_error"
    message = "Something went wrong on our end. We've been notified and are looking into it."
    retry = True


# ---------------------------------------------------------------------------
# Request-ID middleware
# ---------------------------------------------------------------------------

class RequestIDMiddleware:
    """Stamps every request with an X-Request-ID and echoes it in the response."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        # Store on scope directly — avoids conflicts with Starlette State lazy init
        scope["_request_id"] = request_id

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_header)


def _get_request_id(request: Request) -> str:
    return request.scope.get("_request_id") or str(uuid.uuid4())


def _envelope(request: Request, error: ErrorDetail) -> dict:
    return ErrorEnvelope(
        request_id=_get_request_id(request),
        error=error,
    ).model_dump()


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------

async def handle_api_error(request: Request, exc: APIError) -> JSONResponse:
    request_id = _get_request_id(request)
    if exc.status_code >= 500:
        logger.error(
            "api error",
            error_code=exc.error_code,
            message=exc.message,
            request_id=request_id,
            detail=getattr(exc, "_detail", None),
            exc_info=exc,
        )
    else:
        logger.info(
            "api error",
            error_code=exc.error_code,
            message=exc.message,
            request_id=request_id,
        )

    headers = {}
    if exc.retry and exc.retry_after:
        headers["Retry-After"] = str(exc.retry_after)

    return JSONResponse(
        status_code=exc.status_code,
        content=_envelope(
            request,
            ErrorDetail(
                code=exc.error_code,
                message=exc.message,
                field=getattr(exc, "field", None),
                retry=exc.retry,
                retry_after=exc.retry_after,
            ),
        ),
        headers=headers,
    )


async def handle_request_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Maps FastAPI/Pydantic validation errors to the standard 422 envelope."""
    errors = exc.errors()
    first = errors[0] if errors else {}
    # Skip 'body'/'query'/'path' prefix; str(part) handles int indices in array locs
    loc = first.get("loc", ())[1:]
    field = ".".join(str(part) for part in loc) or None
    message = (
        f"'{field}' {first.get('msg', 'is invalid')}."
        if field
        else "The request contains invalid or missing fields."
    )
    return JSONResponse(
        status_code=422,
        content=_envelope(
            request,
            ErrorDetail(
                code="validation_error",
                message=message,
                field=field,
                retry=False,
            ),
        ),
    )


async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all: logs the full trace and returns a safe 500 with a requestId.

    Note: this handler runs inside ServerErrorMiddleware (outside RequestIDMiddleware),
    so we must inject X-Request-ID explicitly — the middleware won't do it.
    """
    request_id = _get_request_id(request)
    logger.error(
        "unhandled exception",
        request_id=request_id,
        traceback=traceback.format_exc(),
    )
    return JSONResponse(
        status_code=500,
        content=_envelope(
            request,
            ErrorDetail(
                code="internal_error",
                message=(
                    f"Something went wrong on our end. "
                    f"Quote reference {request_id} when contacting support."
                ),
                retry=True,
            ),
        ),
        headers={"X-Request-ID": request_id},
    )


# ---------------------------------------------------------------------------
# Registration helper
# ---------------------------------------------------------------------------

def register_handlers(app: FastAPI) -> None:
    """Wire error handlers and RequestIDMiddleware into a FastAPI app."""
    app.add_middleware(RequestIDMiddleware)
    app.add_exception_handler(APIError, handle_api_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, handle_request_validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, handle_unhandled_exception)
