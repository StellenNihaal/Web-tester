import socket

import pytest

import db_guard

db_guard.install()  # before the application is imported, so no connection can be made without it

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import settings  # noqa: E402
from app.database.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402
from app.security.access_control import SESSION_COOKIE_NAME, create_session_token  # noqa: E402

settings.AI_RESULT_REVIEW = False  # no test asks a real AI about its result
settings.VIDEO_STEP_PAUSE_MS = 0  # nobody watches the videos of the tests
settings.OPENAI_API_KEY = ""
settings.ANTHROPIC_API_KEY = ""
settings.OPENROUTER_API_KEY = ""  # tests never send anything to the backup AI of this machine


def pytest_configure() -> None:
    """Stop before collecting anything if the suite is configured for another database."""
    try:
        db_guard.check_configuration(settings.DATABASE_URL)
    except db_guard.UnsafeDatabaseError as exc:
        raise pytest.UsageError(str(exc)) from None


# Hooks instead of a fixture: a nested conftest.py can replace a fixture, but it can only add to a hook.


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup() -> None:
    db_guard.require_active()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown():
    """Fail a test that tried to use another database, even if the code under test hid the error."""
    result = yield
    blocked = [*db_guard.violations]
    db_guard.violations.clear()
    if not db_guard.is_active():
        db_guard.install()
        blocked.append("the test removed the guard (it is active again)")
    if blocked:
        pytest.fail("Test database guard: " + "; ".join(blocked), pytrace=False)
    return result


def session_token(email: str, role: str = "tester") -> str:
    """A valid session of this user, who is created if needed."""
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).first()
        if user is None:
            user = User(email=email, hashed_password="!test-user", full_name=email.split("@")[0], role=role)
            db.add(user)
            db.commit()
        return create_session_token(user)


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
    """For tests that need MySQL: fail at once if it cannot be reached. db_guard.py protects every test anyway."""
    with engine.connect() as conn:
        assert conn.execute(text("SELECT DATABASE()")).scalar() == db_guard.ALLOWED


@pytest.fixture
def signed_in_as():
    """Request headers of another signed-in user: signed_in_as("owner@example.com")."""
    return lambda email: {"Cookie": f"{SESSION_COOKIE_NAME}={session_token(email)}"}


@pytest.fixture(scope="module")
def client() -> TestClient:
    """A TestClient that is signed in as an administrator."""
    with TestClient(app) as test_client:
        # The domain under which the client also stores cookies set by the API.
        test_client.cookies.set(
            SESSION_COOKIE_NAME, session_token("admin@webtester.local", "admin"), domain="testserver.local", path="/"
        )
        yield test_client
