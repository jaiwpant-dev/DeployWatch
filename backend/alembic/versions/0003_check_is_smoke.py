"""Explicit smoke marker on checks.

Adds checks.is_smoke. deployment_id cannot identify smoke checks: the
regular checker stamps the latest deployment on ordinary checks too,
so the timeline latency band (which filtered deployment_id IS NULL)
emptied after the first deployment. Smoke checks now carry
is_smoke=true and the band filters on that.

Existing rows default to false. Historical smoke checks recorded
before this revision are therefore treated as regular evidence; the
band may include those few pre-fix samples. New checks are marked
correctly. (No production database had go-live data when this landed.)

create_all will not add this column to an existing checks table, and
the ORM selects it: run `alembic upgrade head` BEFORE deploying code
that includes the marker.

Revision ID: 0003_check_is_smoke
Revises: 0002_smoke_attempts
Create Date: 2026-12-30

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_check_is_smoke"
down_revision: str | None = "0002_smoke_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "checks",
        sa.Column(
            "is_smoke",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("checks", schema=None) as batch_op:
        batch_op.drop_column("is_smoke")
