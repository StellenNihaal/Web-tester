"""Every address of the API asks for a signed session, except the ones needed to sign in."""
import re

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.security import access_control
from app.security.access_control import SESSION_COOKIE_NAME

PUBLIC = {"/", "/health", "/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/auth/logout"}
PROTECTED = [
    (method.upper(), path)
    for path, methods in app.openapi()["paths"].items()
    if path not in PUBLIC
    for method in methods
]


def test_the_list_of_addresses_is_not_empty() -> None:
    assert len(PROTECTED) > 40
    assert ("GET", "/api/v1/projects") in PROTECTED and ("GET", "/api/v1/evidence/{artifact_id}") in PROTECTED


@pytest.mark.parametrize("environment", ["development", "production"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-User-Email": "admin@webtester.local"},
        {"Cookie": f"{SESSION_COOKIE_NAME}=forged.signature"},
    ],
    ids=["nothing", "email header", "forged cookie"],
)
def test_no_address_answers_without_a_session(
    environment: str, headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", environment)
    visitor = TestClient(app)
    answered = {
        f"{method} {path}": response.status_code
        for method, path in PROTECTED
        if (response := visitor.request(method, re.sub(r"{\w+}", "1", path), headers=headers)).status_code != 401
    }
    assert answered == {}


def test_a_session_cannot_be_forged_when_no_secret_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SECRET_KEY", "")
    assert len(access_control._session_secret()) >= 32
    assert b"dev-only" not in access_control._session_secret()
