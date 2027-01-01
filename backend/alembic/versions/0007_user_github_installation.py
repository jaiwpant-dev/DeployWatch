"""users.github_installation_id/github_login for one-click GitHub connect.

Revision ID: 0007_user_github_installation
Revises: 0006_user_token_version
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0007_user_github_installation"
down_revision: str | None = "0006_user_token_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("github_installation_id", sa.BigInteger(), nullable=True)
    )
    op.add_column(
        "users", sa.Column("github_login", sa.String(length=100), nullable=True)
    )
    op.create_index(
        "ix_users_github_installation_id",
        "users",
        ["github_installation_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_users_github_installation_id", table_name="users")
    op.drop_column("users", "github_login")
    op.drop_column("users", "github_installation_id")
