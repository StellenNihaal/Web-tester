from sqlalchemy import inspect

from app.database.session import check_database_connection, engine

EXPECTED_TABLES = {
    "users",
    "projects",
    "auth_profiles",
    "discovered_pages",
    "discovered_endpoints",
    "test_cases",
    "test_runs",
    "test_results",
    "evidence_artifacts",
    "bug_reports",
    "audit_logs",
    "alembic_version",
}


def test_mysql_connectivity() -> None:
    assert check_database_connection() is True


def test_initial_schema_tables_exist() -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    missing = EXPECTED_TABLES - existing_tables
    assert not missing, f"Missing expected tables in MySQL: {missing}"
