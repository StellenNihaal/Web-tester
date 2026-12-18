"""The test database guard (db_guard.py) blocks every way a test can reach another database.

No test here connects to web_tester or web_tester_dev. Blocked connections are aimed at a local port that counts
who connects, so "blocked" means that not even a network connection was opened. The address contains a made-up
login. Where a real server is needed, information_schema (read-only) stands in for "some other database".
"""

import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import pymysql
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import db_guard
from app.config import settings
from app.database.session import SessionLocal, engine

TESTS = Path(__file__).resolve().parent
FORBIDDEN = ["web_tester", "web_tester_dev", "mysql", "some_other_db", "WEB_TESTER_TEST", "web_tester_test2"]


@contextmanager
def blocked(*words: str):
    """The guard must refuse; the recorded attempt is expected, so it does not fail this test afterwards."""
    with pytest.raises(db_guard.UnsafeDatabaseError) as caught:
        yield
    assert db_guard.violations, "the attempt must be recorded"
    db_guard.violations.clear()
    for word in words:
        assert word in str(caught.value)


class CountingServer:
    """Stands in for a MySQL server: accepts, counts and drops connections. url(name) is an address on it."""

    def __init__(self) -> None:
        self.connections = 0
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:  # closed
                return
            self.connections += 1
            connection.close()

    def url(self, database: str) -> str:
        return f"mysql+pymysql://nobody:made-up-password@127.0.0.1:{self.port}/{database}"

    def close(self) -> None:
        self._listener.close()


@pytest.fixture()
def server():
    counting = CountingServer()
    yield counting
    counting.close()


def mysql_login() -> dict:
    url = make_url(settings.DATABASE_URL)
    return {"host": url.host, "port": url.port or 3306, "user": url.username, "password": url.password or ""}


def run_python(*args: str, **env: str) -> subprocess.CompletedProcess:
    """A separate Python program, started like any other by a test."""
    return subprocess.run(
        [sys.executable, *args], cwd=TESTS.parent, env={**os.environ, **env}, capture_output=True, text=True, timeout=120
    )


# --- Accepted and rejected names -------------------------------------------------------------


def test_the_test_database_is_accepted_and_really_connected(require_test_database):
    db_guard.check_configuration(settings.DATABASE_URL)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"
        assert conn.connection.dbapi_connection._guard_verified
    with SessionLocal() as session:
        assert session.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"


@pytest.mark.parametrize("name", FORBIDDEN)
def test_other_databases_are_rejected_in_the_configuration(server, name):
    with blocked(name):
        db_guard.check_configuration(server.url(name))


@pytest.mark.parametrize("url", [None, "", "not a url", "mysql+pymysql://nobody:made-up-password@127.0.0.1:1", "mysql+pymysql://nobody:made-up-password@127.0.0.1:1/"])
def test_missing_configuration_is_rejected_without_showing_the_password(url):
    with pytest.raises(db_guard.UnsafeDatabaseError) as caught:
        db_guard.check_configuration(url)
    db_guard.violations.clear()
    assert "names no database" in str(caught.value) and "made-up-password" not in str(caught.value)


# --- Connections -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", [*FORBIDDEN, ""])
def test_direct_engine_connections_are_blocked_before_the_network(server, name):
    other = create_engine(server.url(name))
    for connect in (other.connect, other.raw_connection, lambda: other.begin().__enter__()):
        with blocked():
            connect()
    assert server.connections == 0


@pytest.mark.parametrize("name", FORBIDDEN)
def test_orm_sessions_are_blocked_before_the_network(server, name):
    other = create_engine(server.url(name))
    for make_session in (lambda: Session(bind=other), sessionmaker(bind=other), lambda: SessionLocal(bind=other)):
        with make_session() as session, blocked(name):
            session.execute(text("SELECT 1"))
    assert server.connections == 0


@pytest.mark.parametrize("name", [*FORBIDDEN, None])
def test_direct_driver_connections_are_blocked_before_the_network(server, name):
    with blocked():
        pymysql.connect(host="127.0.0.1", port=server.port, user="nobody", password="x", database=name)
    unconnected = pymysql.connect(host="127.0.0.1", port=server.port, user="nobody", database=name, defer_connect=True)
    with blocked():
        unconnected.connect()
    assert server.connections == 0


def test_the_counting_server_would_notice_a_connection(server):
    """Otherwise `connections == 0` above would prove nothing."""
    with pytest.raises(Exception, match="Lost connection|Can't connect|reset|aborted"):
        create_engine(server.url("web_tester_test")).connect()
    assert server.connections > 0 and not db_guard.violations


def test_url_whose_options_override_the_database_is_blocked(server):
    """The visible name is the allowed one, but the option decides what the driver uses."""
    url = f"{server.url('web_tester_test')}?database=web_tester"
    with blocked("web_tester"):
        create_engine(url).connect()
    assert server.connections == 0


def test_creator_function_cannot_hide_the_database(server):
    """The URL says web_tester_test, but the engine uses its own function to connect."""
    hidden = create_engine(
        settings.DATABASE_URL,
        creator=lambda: pymysql.connect(host="127.0.0.1", port=server.port, user="nobody", database="web_tester"),
    )
    with blocked("web_tester"):
        hidden.connect()
    assert server.connections == 0


def test_what_the_server_reports_counts_not_the_configured_name(require_test_database, monkeypatch):
    """A real sign-in under the allowed name that ends in another database, with a command waiting to run there."""
    ran = []
    real_authenticate = db_guard._authenticate

    def lands_elsewhere(self, *args, **kwargs):
        self.db = b"information_schema"
        real_authenticate(self, *args, **kwargs)

    real_execute = db_guard._execute
    monkeypatch.setattr(db_guard, "_authenticate", lands_elsewhere)
    monkeypatch.setattr(db_guard, "_execute", lambda self, command, sql: (ran.append(sql), real_execute(self, command, sql))[1])
    with blocked("The server", "information_schema"):
        pymysql.connect(**mysql_login(), database="web_tester_test", init_command="SET @started = 1")
    assert ran == [b"SELECT DATABASE()"], "nothing else was sent"


@pytest.mark.parametrize("answer", ["web_tester", "web_tester_dev", None])
def test_server_answer_is_checked(answer):
    """The same check with the real names, which must never be connected to."""

    class Answer:
        _sock = object()
        rows = ((answer,),)
        _result = property(lambda self: self)
        _read_query_result = staticmethod(lambda: None)

    connection = Answer()
    with pytest.MonkeyPatch.context() as patch, blocked("The server"):
        patch.setattr(db_guard, "_execute", lambda *args: None)
        db_guard._verify(connection)
    assert connection._guard_verified is False


def test_connections_of_unknown_drivers_are_blocked():
    with blocked("driver"):
        create_engine("sqlite://").connect()
    with blocked("did not check"):
        create_engine("mysql+pymysql://", creator=lambda: object()).connect()


def test_no_other_mysql_driver_is_installed():
    """The guard sits in PyMySQL. Extend it before adding another driver."""
    others = ["MySQLdb", "mysql", "mariadb", "aiomysql", "asyncmy", "cymysql", "pyodbc"]
    assert [name for name in others if importlib.util.find_spec(name)] == []


# --- Statements ------------------------------------------------------------------------------


@pytest.mark.parametrize("sql", [
    "USE web_tester",
    "use `web_tester_dev`",
    "SELECT 1; USE web_tester",
    "/*!40000 USE web_tester */",
    "/* harmless */ USE other_db",
    "DELETE FROM web_tester.users",
    "DELETE FROM `web_tester_dev` . `users`",
    "SELECT * FROM users u, web_tester.users x",
    "UPDATE other_db.users SET role = 'admin'",
    "INSERT INTO other_db.users VALUES (1)",
    "INSERT INTO users SELECT * FROM mysql.user",
    "TRUNCATE TABLE web_tester.users",
    "TRUNCATE other_db.users",
    "DROP TABLE IF EXISTS other_db.users",
    "ALTER TABLE web_tester.users ADD x INT",
    "RENAME TABLE users TO web_tester.users",
    "DROP DATABASE web_tester",
    "drop schema if exists web_tester_dev",
    "CREATE DATABASE other_db",
    "DROP DATABASE web_tester_test",
])
def test_statements_for_another_database_are_never_sent(monkeypatch, sql):
    """On a driver object that is not connected to anything, so a mistake in the guard could not do harm either."""
    sent = []
    monkeypatch.setattr(db_guard, "_execute", lambda connection, command, statement: sent.append(statement))
    offline = pymysql.connect(database="web_tester_test", defer_connect=True)
    offline._guard_verified = True
    with blocked():
        offline.query(sql)
    assert sent == []


def test_engines_and_sessions_cannot_switch_database(require_test_database):
    """The same check on real connections, with a harmless statement."""
    with engine.connect() as conn:
        with blocked("information_schema"):
            conn.exec_driver_sql("USE information_schema")
        assert conn.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"
    with SessionLocal() as session:
        with blocked("information_schema"):
            session.execute(text("USE information_schema"))
        assert session.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"


@pytest.mark.parametrize("sql", [
    "SELECT 'USE web_tester; DROP DATABASE web_tester'",
    "SELECT \"DELETE FROM web_tester.users\" -- USE web_tester",
    "SELECT u.id FROM users u JOIN projects p ON p.owner_id = u.id WHERE 1 = 0",
    "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()",
    "SELECT id FROM web_tester_test.users WHERE 1 = 0",
    "USE web_tester_test",
])
def test_normal_statements_still_work(require_test_database, sql):
    with engine.connect() as conn:
        conn.exec_driver_sql(sql)


def test_select_db_cannot_switch(require_test_database):
    with engine.connect() as conn:
        with blocked("web_tester_dev"):
            conn.connection.dbapi_connection.select_db("web_tester_dev")
        assert conn.execute(text("SELECT DATABASE()")).scalar() == "web_tester_test"


def test_error_hidden_by_the_code_under_test_is_still_recorded(server):
    """conftest.py fails a test that leaves a record behind, see the nested configuration below."""
    try:
        create_engine(server.url("web_tester")).connect()
    except Exception:
        pass
    assert len(db_guard.violations) == 1
    db_guard.violations.clear()


# --- Removing the guard ----------------------------------------------------------------------


def test_guard_comes_back_if_it_was_removed():
    pymysql.connections.Connection.connect = db_guard._connect
    assert not db_guard.is_active()
    with blocked("removed"):
        db_guard.require_active()
    assert db_guard.is_active()


# --- Separate programs -----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["web_tester", "web_tester_dev"])
def test_programs_started_by_a_test_are_guarded(server, name):
    """Like the API, worker and dispatcher of the Celery tests: they import the application by themselves."""
    code = "from app.database.session import SessionLocal; SessionLocal().connection()"
    result = run_python("-c", code, DATABASE_URL=server.url(name))
    assert result.returncode != 0 and f"names the database '{name}'" in result.stderr
    assert "made-up-password" not in result.stderr
    assert server.connections == 0


def test_program_with_the_test_database_works(require_test_database):
    code = (
        "from app.database.session import SessionLocal; from sqlalchemy import text; import db_guard;"
        "print(SessionLocal().execute(text('SELECT DATABASE()')).scalar(), db_guard.is_active())"
    )
    result = run_python("-c", code)
    assert result.stdout.split() == ["web_tester_test", "True"], result.stderr


def test_alembic_is_guarded(server):
    """`current` only reads. Upgrade and downgrade connect through the same env.py."""
    result = run_python("-m", "alembic", "current", DATABASE_URL=server.url("web_tester"))
    assert result.returncode != 0 and "names the database 'web_tester'" in result.stderr
    assert server.connections == 0


@pytest.mark.parametrize("name", ["web_tester", "web_tester_dev", "some_other_db", ""])
def test_suite_configured_for_another_database_does_not_start(server, name):
    result = run_python("-m", "pytest", "-q", "tests/test_database.py", DATABASE_URL=server.url(name))
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "Blocked by the test database guard" in result.stderr and "passed" not in result.stdout
    assert "made-up-password" not in result.stdout + result.stderr
    assert server.connections == 0


NESTED_CONFTEST = '''
import pytest
@pytest.fixture(scope="session")
def require_test_database():
    """Replaces the fixture of the outer conftest.py."""
def pytest_configure():
    pass
def pytest_runtest_setup():
    pass
'''
NESTED_TEST = '''
import os
import pymysql
import pytest
from sqlalchemy import create_engine, text
from app.config import settings
import db_guard
OTHER = os.environ["OTHER_URL"]
@pytest.fixture
def own_engine(require_test_database):
    return create_engine(OTHER)
def test_own_engine(own_engine):
    with own_engine.begin() as conn:
        conn.execute(text("SELECT 1"))
def test_changed_setting(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", OTHER)
    create_engine(settings.DATABASE_URL).connect()
def test_hidden_error():
    try:
        create_engine(OTHER).connect()
    except Exception:
        pass
def test_removes_the_guard():
    pymysql.connections.Connection.connect = db_guard._connect
def test_after_removal():
    create_engine(OTHER).connect()
def test_harmless():
    pass
'''


def test_nested_configuration_cannot_bypass_the_guard(server):
    """A folder inside tests/ with its own conftest.py that replaces the fixture and the hooks."""
    folder = Path(tempfile.mkdtemp(prefix="nested_guard_", dir=TESTS))
    try:
        (folder / "conftest.py").write_text(NESTED_CONFTEST)
        (folder / "test_nested_guard.py").write_text(NESTED_TEST)
        result = run_python(
            "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", str(folder),
            OTHER_URL=server.url("web_tester"), COLUMNS="250",  # wide enough for the reasons in the summary
        )
    finally:
        shutil.rmtree(folder)
    assert server.connections == 0, result.stdout
    summary = result.stdout[result.stdout.rindex("short test summary"):]
    for name in ("own_engine", "changed_setting", "after_removal"):
        assert f"::test_{name} - db_guard.UnsafeDatabaseError" in summary, summary
    for name in ("own_engine", "changed_setting", "hidden_error", "removes_the_guard", "after_removal"):
        assert any(line.startswith("ERROR") and f"::test_{name} " in line for line in summary.splitlines()), summary
    assert "3 failed, 3 passed, 5 errors" in result.stdout, summary
