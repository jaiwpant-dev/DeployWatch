"""Durable smoke attempt claims.

Adds smoke_attempts: one claimed row per smoke-check attempt, unique
on (deployment_id, attempt_number). This is the claim that lets the
internal checker sweep rescue deployments whose background smoke task
was lost, without ever double-running an attempt. New table only, so
existing deployments data is untouched.

Revision ID: 0002_smoke_attempts
Revises: 0001_initial
Create Date: 2026-12-30

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_smoke_attempts"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "smoke_attempts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("deployment_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "deployment_id", "attempt_number", name="uq_smoke_attempt_deployment_number"
        ),
    )
    with op.batch_alter_table("smoke_attempts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_smoke_attempts_deployment_id"),
            ["deployment_id"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("smoke_attempts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_smoke_attempts_deployment_id"))
    op.drop_table("smoke_attempts")
