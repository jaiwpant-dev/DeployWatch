"""users.github_* for the persistent GitHub connection.

The OAuth token column holds ciphertext only
(app/core/token_crypto.py); disconnect clears all three columns.

Revision ID: 0007_user_github_connection
Revises: 0006_user_token_version
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0007_user_github_connection"
down_revision: str | None = "0006_user_token_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("github_token_encrypted", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("github_login", sa.String(100), nullable=True))
    op.add_column(
        "users",
        sa.Column("github_connected_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "github_connected_at")
    op.drop_column("users", "github_login")
    op.drop_column("users", "github_token_encrypted")
