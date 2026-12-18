"""Keeps the test suite away from every database except web_tester_test.

conftest.py installs this before the application is imported. It sits in PyMySQL, the only MySQL driver in this
project, so it covers the application's engine, ORM sessions, engines made by a test, Alembic and direct PyMySQL
connections alike. No test or fixture has to ask for it, and there is no switch to turn it off.

- Before connecting: the database name must be web_tester_test. Otherwise no network connection is opened.
- Right after signing in, before any other statement: SELECT DATABASE() must return web_tester_test.
- For every statement: switching to another database, naming one, or creating or dropping one is refused.

Python programs started by a test get the same protection through guarded_python/sitecustomize.py.
"""

import os
import re
from pathlib import Path

from pymysql.connections import Connection
from pymysql.constants import COMMAND
from sqlalchemy import event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import Pool

ALLOWED = "web_tester_test"
# information_schema is the server's read-only catalogue, which SQLAlchemy and Alembic use to look at the tables.
_READABLE = {ALLOWED.encode(), b"information_schema"}

violations: list[str] = []  # blocked attempts; conftest.py fails the test that made one


class UnsafeDatabaseError(RuntimeError):
    """A test tried to use a database other than web_tester_test."""


def _refuse(reason: str):
    violations.append(reason)
    raise UnsafeDatabaseError(f"Blocked by the test database guard: {reason}. Tests may only use {ALLOWED}.")


def check_name(name: object, source: str) -> None:
    if isinstance(name, bytes):
        name = name.decode("utf-8", "replace")
    if not name:
        _refuse(f"{source} names no database")
    if name != ALLOWED:
        _refuse(f"{source} names the database {name!r}")


def check_configuration(url: object) -> None:
    """The configured database, without connecting. Never repeats the URL, which contains the password."""
    try:
        name = make_url(url).database
    except Exception:
        name = None
    check_name(name, "DATABASE_URL")


# --- Statements ------------------------------------------------------------------------------

# Text values and comments are ignored, so saving "DROP DATABASE x" as data is fine. MySQL executes /*! ... */.
_IGNORED = re.compile(
    rb"""'(?:[^'\\]|\\.|'')*+' | "(?:[^"\\]|\\.|"")*+" | /\*(?!!).*?\*/ | --\s[^\n]* | \#[^\n]*""", re.X | re.S
)
_NAME = rb"`?([\w$-]+)`?"
_USE = re.compile(rb"(?:^|;|/\*!\d*)\s*USE\s+" + _NAME, re.I)
_WHOLE_DATABASE = re.compile(rb"\b(?:CREATE|DROP|ALTER)\s+(?:DATABASE|SCHEMA)\b", re.I)
_OTHER_PROJECT_DATABASE = re.compile(rb"(?<![\w$.-])`?(web_tester(?:_dev)?)`?\s*\.", re.I)
_TABLE_OF_DATABASE = re.compile(
    rb"\b(?:FROM|JOIN|INTO|UPDATE|TABLE|TRUNCATE|EXISTS|REFERENCES)\s+" + _NAME + rb"\s*\.\s*[`\w]", re.I
)


def check_statement(sql: bytes) -> None:
    sql = _IGNORED.sub(b" ", sql)
    if _WHOLE_DATABASE.search(sql):
        _refuse("a statement creates, changes or drops a whole database")
    for pattern, allowed in (
        (_USE, {ALLOWED.encode()}), (_OTHER_PROJECT_DATABASE, set()), (_TABLE_OF_DATABASE, _READABLE)
    ):
        for name in pattern.findall(sql):
            if name.lower() not in allowed:
                _refuse(f"a statement uses the database {name.decode('utf-8', 'replace')!r}")


# --- Driver ----------------------------------------------------------------------------------

_connect = Connection.connect
_authenticate = Connection._request_authentication
_execute = Connection._execute_command


def _verify(connection: Connection) -> None:
    """Ask the server which database this connection really uses."""
    connection._guard_verified = False
    _execute(connection, COMMAND.COM_QUERY, b"SELECT DATABASE()")
    connection._read_query_result()
    rows = connection._result.rows
    check_name(rows[0][0] if rows else None, "The server")
    connection._guard_verified = True


def _guarded_connect(self, *args, **kwargs):
    check_name(self.db, "The connection")
    return _connect(self, *args, **kwargs)


def _guarded_authenticate(self, *args, **kwargs):
    _authenticate(self, *args, **kwargs)
    _verify(self)  # before init_command and anything else; connect() closes the connection if this fails


def _guarded_execute(self, command, sql):
    if command == COMMAND.COM_INIT_DB:
        check_name(sql, "select_db()")
    elif command == COMMAND.COM_QUERY:
        if not getattr(self, "_guard_verified", False):
            _verify(self)
        check_statement(sql.encode(self.encoding) if isinstance(sql, str) else bytes(sql))
    return _execute(self, command, sql)


_PATCHES = {
    "connect": _guarded_connect,
    "_request_authentication": _guarded_authenticate,
    "_execute_command": _guarded_execute,
}


def _only_pymysql(dialect, record, cargs, cparams):
    if dialect.driver != "pymysql":
        _refuse(f"an engine uses the driver {dialect.driver!r}, which the guard cannot check")


def _only_verified(dbapi_connection, record):
    """Also covers engines with their own creator function."""
    if not getattr(dbapi_connection, "_guard_verified", False):
        _refuse("an engine uses a connection that the guard did not check")


def is_active() -> bool:
    return (
        all(getattr(Connection, name) is guarded for name, guarded in _PATCHES.items())
        and event.contains(Pool, "connect", _only_verified)
        and event.contains(Engine, "do_connect", _only_pymysql)
    )


def install() -> None:
    """Protect this process and the Python programs it starts. Safe to call again."""
    for name, guarded in _PATCHES.items():
        setattr(Connection, name, guarded)
    if not event.contains(Pool, "connect", _only_verified):
        event.listen(Pool, "connect", _only_verified)
    if not event.contains(Engine, "do_connect", _only_pymysql):
        event.listen(Engine, "do_connect", _only_pymysql)
    folder = str(Path(__file__).with_name("guarded_python"))
    others = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and p != folder]
    os.environ["PYTHONPATH"] = os.pathsep.join([folder, *others])


def require_active() -> None:
    if not is_active():
        install()
        _refuse("the guard had been removed (it is active again)")
