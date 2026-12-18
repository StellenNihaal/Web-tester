"""add_test_generation_job

Revision ID: c9f7ab13e548
Revises: b8e6fa02d437
Create Date: 2026-12-16 20:00:00.000000

Adds test_cases.generation_job_id: the generation job ("test batch") that wrote the test.
Existing tests are linked where the job history shows which job wrote them.
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "c9f7ab13e548"
down_revision: Union[str, Sequence[str], None] = "b8e6fa02d437"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BigId = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")


def upgrade() -> None:
    op.add_column("test_cases", sa.Column("generation_job_id", BigId, nullable=True))
    op.create_foreign_key(
        "fk_test_cases_generation_job_id", "test_cases", "background_jobs",
        ["generation_job_id"], ["id"], ondelete="SET NULL",
    )
    _link_existing_rows(op.get_bind())


def downgrade() -> None:
    count = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM test_cases WHERE generation_job_id IS NOT NULL")
    ).scalar()
    if count:
        raise RuntimeError(
            f"Refusing to downgrade: {int(count)} test case(s) belong to a test batch, and a later upgrade "
            "cannot fully restore that. Clear test_cases.generation_job_id first."
        )
    op.drop_constraint("fk_test_cases_generation_job_id", "test_cases", type_="foreignkey")
    op.drop_column("test_cases", "generation_job_id")


def _link_existing_rows(conn: sa.engine.Connection) -> None:
    jobs = conn.execute(
        sa.text(
            "SELECT id, project_id, job_type, status, started_at, result_reference FROM background_jobs"
            " WHERE job_type IN ('frontend_test_generation', 'backend_test_generation')"
            " AND started_at IS NOT NULL ORDER BY id DESC"
        )
    ).mappings().all()

    for job in jobs:
        ref = job["result_reference"]
        ref = json.loads(ref) if isinstance(ref, (str, bytes)) else ref
        case_ids = ref.get("test_case_ids") if isinstance(ref, dict) else None
        if case_ids:
            conn.execute(
                sa.text(
                    "UPDATE test_cases SET generation_job_id = :job WHERE project_id = :project_id AND id IN :ids"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"job": job["id"], "project_id": job["project_id"], "ids": case_ids},
            )

    # A job that was cancelled while the AI answered has saved its tests without listing them.
    # Newest job first, so each test goes to the last such job that started before it was saved.
    for job in jobs:
        if job["status"] not in ("cancelled", "failed"):
            continue
        conn.execute(
            sa.text(
                "UPDATE test_cases SET generation_job_id = :job"
                " WHERE project_id = :project_id AND module_type = :module AND generation_job_id IS NULL"
                " AND created_by_ai = 1 AND created_at >= :started"
                " AND created_at < DATE_ADD(:started, INTERVAL 1 HOUR)"
                " AND JSON_EXTRACT(structured_definition, '$.plan_id') IS NULL"
                " AND JSON_EXTRACT(structured_definition, '$.auto_signup_batch_id') IS NULL"
            ),
            {
                "job": job["id"],
                "project_id": job["project_id"],
                "module": job["job_type"].split("_")[0],
                "started": job["started_at"],
            },
        )
