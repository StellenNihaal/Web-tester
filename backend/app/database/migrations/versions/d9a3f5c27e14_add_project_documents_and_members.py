"""add_project_documents_and_members

Revision ID: d9a3f5c27e14
Revises: c4d8e1b7f290
Create Date: 2026-12-31 18:00:00.000000

Adds project_documents and project_members. Documents of conversations that have a project move to the project.
"""
import json
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = "d9a3f5c27e14"
down_revision: Union[str, Sequence[str], None] = "c4d8e1b7f290"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID = sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql")
_TIME = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    documents = op.create_table(
        "project_documents",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("kind", sa.Enum("requirement", "brief", name="document_kind_enum"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("text", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql"), nullable=False),
        sa.Column("is_cut", sa.Boolean(), nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_project_documents_project_id", "project_documents", ["project_id"])
    op.create_table(
        "project_members",
        sa.Column("id", _ID, autoincrement=True, nullable=False),
        sa.Column("project_id", _ID, nullable=False),
        sa.Column("user_id", _ID, nullable=False),
        sa.Column("created_at", _TIME, nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
    )
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])

    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, project_id, documents FROM chat_sessions WHERE project_id IS NOT NULL ORDER BY id")).all()
    newest: dict[tuple[int, str], dict] = {}
    moved: list[int] = []
    for session_id, project_id, stored in rows:
        found = json.loads(stored) if isinstance(stored, (str, bytes)) else stored
        for d in found or []:
            newest[(project_id, d["name"])] = d
        if found:
            moved.append(session_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if newest:
        op.bulk_insert(documents, [
            {"project_id": p, "kind": "requirement", "name": name[:120], "text": d["text"], "is_cut": bool(d.get("cut")), "created_at": now}
            for (p, name), d in newest.items()
        ])
    for session_id in moved:
        bind.execute(sa.text("UPDATE chat_sessions SET documents = '[]' WHERE id = :id"), {"id": session_id})


def downgrade() -> None:
    bind = op.get_bind()
    kept = {t: bind.execute(sa.text(f"SELECT COUNT(*) FROM {t}")).scalar() or 0 for t in ("project_documents", "project_members")}
    if any(kept.values()):
        raise RuntimeError(
            f"Refusing to downgrade: {kept['project_documents']} document(s) and {kept['project_members']} shared access(es) exist. Delete them first."
        )
    op.drop_table("project_members")
    op.drop_table("project_documents")
