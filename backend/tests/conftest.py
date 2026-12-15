import socket

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.config import settings
from app.database.session import engine
from app.main import app


@pytest.fixture(autouse=True)
def _resolve_placeholder_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve example.com names to a public IP so URL validation does not depend on live DNS."""
    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if isinstance(host, str) and (host == "example.com" or host.endswith(".example.com")):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 80))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


@pytest.fixture(scope="session")
def require_test_database() -> None:
    """Refuse to run database-writing tests anywhere except web_tester_test."""
    if make_url(settings.DATABASE_URL).database != "web_tester_test":
        pytest.fail("DATABASE_URL must point to web_tester_test.", pytrace=False)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"


@pytest.fixture(scope="module")
def client() -> TestClient:
    """Provide a FastAPI TestClient instance."""
    with TestClient(app) as test_client:
        yield test_client
