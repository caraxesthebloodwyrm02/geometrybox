from __future__ import annotations

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from notebook_engine.errors import (
    APIError,
    AuthError,
    ConflictError,
    ErrorDetail,
    ErrorEnvelope,
    ForbiddenError,
    InternalError,
    NotFoundError,
    RateLimitError,
    ServiceUnavailableError,
    UpstreamError,
    ValidationError,
    register_handlers,
)

# ---------------------------------------------------------------------------
# Minimal app fixture — wired with register_handlers
# ---------------------------------------------------------------------------


def _make_app() -> FastAPI:
    app = FastAPI()
    register_handlers(app)

    @app.get("/ok")
    def ok_route():
        return {"ok": True}

    @app.get("/not-found")
    def not_found_route():
        raise NotFoundError("Resource not found")

    @app.get("/conflict")
    def conflict_route():
        raise ConflictError("Stale revision — please refresh")

    @app.get("/upstream")
    def upstream_route():
        raise UpstreamError("Stripe is down", retry_after=15)

    @app.get("/rate-limit")
    def rate_limit_route():
        raise RateLimitError()

    @app.get("/service-unavail")
    def service_unavail_route():
        raise ServiceUnavailableError("Compass unavailable")

    @app.get("/validation/{item_id}")
    def validation_route(item_id: int):
        return {"item_id": item_id}

    @app.get("/crash")
    def crash_route():
        raise RuntimeError("kaboom")

    return app


@pytest.fixture(scope="module")
def client():
    return TestClient(_make_app())


@pytest.fixture(scope="module")
def crash_client():
    # raise_server_exceptions=False lets us see the 500 response instead of re-raising
    return TestClient(_make_app(), raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Error models
# ---------------------------------------------------------------------------


class TestErrorModels:
    def test_error_detail_defaults(self):
        d = ErrorDetail(code="not_found", message="Not found")
        assert d.field is None
        assert d.retry is False
        assert d.retry_after == 0

    def test_error_detail_with_field(self):
        d = ErrorDetail(code="validation_error", message="Bad field", field="email")
        assert d.field == "email"

    def test_error_detail_full(self):
        d = ErrorDetail(code="rate_limited", message="Slow down", retry=True, retry_after=30)
        assert d.retry is True
        assert d.retry_after == 30

    def test_envelope_round_trip(self):
        d = ErrorDetail(code="conflict", message="Conflict")
        env = ErrorEnvelope(request_id="req-123", error=d)
        dumped = env.model_dump()
        assert dumped["request_id"] == "req-123"
        assert dumped["error"]["code"] == "conflict"
        assert dumped["error"]["retry"] is False


# ---------------------------------------------------------------------------
# APIError hierarchy
# ---------------------------------------------------------------------------


class TestAPIErrorSubclasses:
    def test_not_found(self):
        e = NotFoundError("Missing")
        assert e.status_code == 404
        assert e.error_code == "not_found"
        assert e.message == "Missing"
        assert e.retry is False

    def test_not_found_default_message(self):
        e = NotFoundError()
        assert "couldn't find" in e.message

    def test_conflict(self):
        e = ConflictError("Stale")
        assert e.status_code == 409
        assert e.error_code == "conflict"
        assert e.retry is False

    def test_upstream_defaults(self):
        e = UpstreamError()
        assert e.status_code == 502
        assert e.error_code == "upstream_error"
        assert e.retry is True
        assert e.retry_after == 10

    def test_upstream_custom_retry_after(self):
        e = UpstreamError(retry_after=25)
        assert e.retry_after == 25

    def test_rate_limit(self):
        e = RateLimitError()
        assert e.status_code == 429
        assert e.retry is True
        assert e.retry_after == 30

    def test_service_unavailable(self):
        e = ServiceUnavailableError("Down")
        assert e.status_code == 503
        assert e.error_code == "service_unavailable"
        assert e.retry is True
        assert e.retry_after == 10

    def test_validation_error_with_field(self):
        e = ValidationError("Bad input", field="email")
        assert e.status_code == 400
        assert e.field == "email"
        assert e.retry is False

    def test_internal_error(self):
        e = InternalError()
        assert e.status_code == 500
        assert e.retry is True

    def test_auth_error(self):
        e = AuthError()
        assert e.status_code == 401
        assert e.error_code == "unauthenticated"

    def test_forbidden_error(self):
        e = ForbiddenError()
        assert e.status_code == 403
        assert e.error_code == "forbidden"

    def test_api_error_is_exception(self):
        e = NotFoundError("x")
        assert isinstance(e, APIError)
        assert isinstance(e, Exception)

    def test_detail_param_not_leaked(self):
        e = InternalError(detail={"db_error": "connection refused"})
        assert e._detail == {"db_error": "connection refused"}


# ---------------------------------------------------------------------------
# APIError handler — HTTP responses
# ---------------------------------------------------------------------------


class TestAPIErrorHandler:
    def test_404_envelope_shape(self, client):
        res = client.get("/not-found")
        assert res.status_code == 404
        body = res.json()
        assert "request_id" in body
        assert body["error"]["code"] == "not_found"
        assert body["error"]["message"] == "Resource not found"
        assert body["error"]["retry"] is False
        assert body["error"]["retry_after"] == 0

    def test_409_envelope(self, client):
        res = client.get("/conflict")
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "conflict"
        assert res.json()["error"]["retry"] is False

    def test_upstream_502_with_retry_header(self, client):
        res = client.get("/upstream")
        assert res.status_code == 502
        body = res.json()
        assert body["error"]["code"] == "upstream_error"
        assert body["error"]["retry"] is True
        assert body["error"]["retry_after"] == 15
        assert res.headers.get("retry-after") == "15"

    def test_rate_limit_429_with_retry_header(self, client):
        res = client.get("/rate-limit")
        assert res.status_code == 429
        assert res.json()["error"]["code"] == "rate_limited"
        assert res.headers.get("retry-after") == "30"

    def test_service_unavailable_503(self, client):
        res = client.get("/service-unavail")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "service_unavailable"
        assert res.json()["error"]["retry"] is True

    def test_no_retry_header_when_retry_false(self, client):
        res = client.get("/not-found")
        assert res.headers.get("retry-after") is None

    def test_request_id_in_response_header(self, client):
        res = client.get("/not-found")
        assert "x-request-id" in res.headers

    def test_custom_request_id_echoed_in_body(self, client):
        res = client.get("/not-found", headers={"X-Request-ID": "my-trace-id"})
        assert res.json()["request_id"] == "my-trace-id"

    def test_custom_request_id_echoed_in_header(self, client):
        res = client.get("/not-found", headers={"X-Request-ID": "my-trace-id"})
        assert res.headers["x-request-id"] == "my-trace-id"

    def test_ok_route_unaffected(self, client):
        res = client.get("/ok")
        assert res.status_code == 200
        assert res.json() == {"ok": True}


# ---------------------------------------------------------------------------
# RequestValidationError handler → 422
# ---------------------------------------------------------------------------


class TestValidationErrorHandler:
    def test_invalid_path_param_returns_422(self, client):
        res = client.get("/validation/not-an-int")
        assert res.status_code == 422

    def test_422_has_standard_envelope(self, client):
        res = client.get("/validation/not-an-int")
        body = res.json()
        assert "request_id" in body
        assert body["error"]["code"] == "validation_error"
        assert body["error"]["retry"] is False

    def test_422_field_populated(self, client):
        res = client.get("/validation/not-an-int")
        # Path param name or similar should be in field
        assert res.json()["error"]["field"] is not None


# ---------------------------------------------------------------------------
# Catch-all unhandled exception handler → 500
# ---------------------------------------------------------------------------


class TestUnhandledExceptionHandler:
    def test_unhandled_returns_500(self, crash_client):
        res = crash_client.get("/crash")
        assert res.status_code == 500

    def test_500_envelope_shape(self, crash_client):
        res = crash_client.get("/crash")
        body = res.json()
        assert "request_id" in body
        assert body["error"]["code"] == "internal_error"
        assert body["error"]["retry"] is True

    def test_500_message_contains_request_id(self, crash_client):
        res = crash_client.get("/crash")
        body = res.json()
        # The message should tell the user to quote the request_id
        assert body["request_id"] in body["error"]["message"]

    def test_500_has_x_request_id_header(self, crash_client):
        res = crash_client.get("/crash")
        assert "x-request-id" in res.headers
