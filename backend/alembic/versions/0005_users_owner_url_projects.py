"""User accounts and URL-only projects.

Adds the users table (email/password login, scrypt hashes only) and
projects.owner_id (nullable FK: existing demo/admin projects stay
owner-null, publicly readable, access-key managed). github_owner,
github_repo, and repository_id become nullable so a registered user
can add a site by URL alone, with no GitHub repository behind it.

Run `alembic upgrade head` BEFORE deploying code that selects
owner_id/users: create_all adds the new table locally but never
alters the existing projects table.

Downgrade restores NOT NULL on the GitHub/repository columns, so it
only succeeds while no URL-only (null-GitHub) projects exist; delete
or backfill those rows first. Dropping users also drops every
account, by design of a downgrade.

Revision ID: 0005_users_owner_url_projects
Revises: 0004_investigations
Create Date: 2027-01-01

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_users_owner_url_projects"
down_revision: str | None = "0004_investigations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    # Batch mode: SQLite cannot alter column nullability or add a
    # foreign key in place; Postgres applies the same operations
    # directly. render_as_batch is set in alembic/env.py.
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("owner_id", sa.String(length=36), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_projects_owner_id_users", "users", ["owner_id"], ["id"]
        )
        batch_op.alter_column(
            "github_owner",
            existing_type=sa.String(length=100),
            nullable=True,
        )
        batch_op.alter_column(
            "github_repo",
            existing_type=sa.String(length=100),
            nullable=True,
        )
        batch_op.alter_column(
            "repository_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_projects_owner_id", table_name="projects")
    with op.batch_alter_table("projects", schema=None) as batch_op:
        batch_op.drop_constraint("fk_projects_owner_id_users", type_="foreignkey")
        batch_op.drop_column("owner_id")
        batch_op.alter_column(
            "github_owner",
            existing_type=sa.String(length=100),
            nullable=False,
        )
        batch_op.alter_column(
            "github_repo",
            existing_type=sa.String(length=100),
            nullable=False,
        )
        batch_op.alter_column(
            "repository_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
