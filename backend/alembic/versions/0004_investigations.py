"""Persisted failure investigations.

Adds the investigations table (new table only, so ``create_all``
also adds it to existing local databases; Alembic is the production
path). Rows are append-only evidence in the frozen contract shape;
GET serves the latest per incident.

Revision ID: 0004_investigations
Revises: 0003_check_is_smoke
Create Date: 2026-12-30

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_investigations"
down_revision: str | None = "0003_check_is_smoke"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "investigations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "incident_id",
            sa.String(length=36),
            sa.ForeignKey("incidents.id"),
            nullable=False,
        ),
        sa.Column(
            "suspected_deployment_id",
            sa.String(length=36),
            sa.ForeignKey("deployments.id"),
            nullable=True,
        ),
        sa.Column("base_sha", sa.String(length=64), nullable=True),
        sa.Column("head_sha", sa.String(length=64), nullable=True),
        sa.Column("confidence", sa.String(length=20), nullable=False),
        sa.Column("changed_files", sa.JSON(), nullable=False),
        sa.Column("affected_modules", sa.JSON(), nullable=False),
        sa.Column("check_first", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("llm_available", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_investigations_incident_id", "investigations", ["incident_id"])
    op.create_index("ix_investigations_created_at", "investigations", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_investigations_created_at", table_name="investigations")
    op.drop_index("ix_investigations_incident_id", table_name="investigations")
    op.drop_table("investigations")
