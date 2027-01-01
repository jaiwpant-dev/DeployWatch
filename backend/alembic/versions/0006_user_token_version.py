"""users.token_version for logout revocation.

Revision ID: 0006_user_token_version
Revises: 0005_users_owner_url_projects
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0006_user_token_version"
down_revision: str | None = "0005_users_owner_url_projects"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
