import pytest
from fastapi import FastAPI, HTTPException, status
from fastapi.testclient import TestClient

from src import errors
from src.config import load


def test_production_refuses_to_start_without_secrets():
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        load({"APP_ENV": "production", "DATABASE_URL": "postgresql://x"})


def test_production_refuses_short_jwt_secret():
    with pytest.raises(RuntimeError, match="32"):
        load({"APP_ENV": "production", "DATABASE_URL": "x", "JWT_SECRET": "short"})


def test_development_has_working_defaults():
    s = load({})
    assert not s.is_prod
    assert s.migration_database_url == s.database_url


def _client():
    app = FastAPI()
    errors.install(app)

    @app.get("/items/{n}")
    def item(n: int):
        if n == 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {"code": "cart_closed", "message": "Cart is closed."},
            )
        if n == 2:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: x")
        raise ValueError("secret internals")

    return TestClient(app, raise_server_exceptions=False)


def test_coded_http_error_keeps_its_code():
    r = _client().get("/items/1")
    assert r.status_code == 409
    assert r.json() == {
        "error": {"code": "cart_closed", "message": "Cart is closed.", "fields": None}
    }


def test_plain_http_error_gets_code_from_status():
    r = _client().get("/items/2")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"


def test_unknown_route_uses_error_shape():
    r = _client().get("/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_validation_error_lists_fields():
    r = _client().get("/items/abc")
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "validation_error"
    assert set(body["fields"]) == {"n"}


def test_unhandled_error_does_not_leak_details():
    r = _client().get("/items/3")
    assert r.status_code == 500
    assert "secret" not in r.text
    assert r.json()["error"]["code"] == "internal_error"


def test_responses_carry_request_id():
    from main import app

    r = TestClient(app).get("/api/openapi.json")
    assert r.status_code == 200
    assert len(r.headers["X-Request-ID"]) == 32
