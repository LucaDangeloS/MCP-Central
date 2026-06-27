"""Servers belong to multiple groups (many-to-many).

Replaces the single ``mcp_servers.group_id`` foreign key with a
``server_groups`` association table.

Revision ID: 0009
Revises: 0008
Create Date: 2026-06-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "server_groups",
        sa.Column("server_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["server_id"],
            ["mcp_servers.id"],
            name="fk_server_groups_mcp_servers",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name="fk_server_groups_groups",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("server_id", "group_id"),
    )

    # Migrate existing single-group memberships into the association table.
    op.execute(
        "INSERT INTO server_groups (server_id, group_id) "
        "SELECT id, group_id FROM mcp_servers WHERE group_id IS NOT NULL"
    )

    with op.batch_alter_table("mcp_servers") as batch_op:
        batch_op.drop_column("group_id")


def downgrade() -> None:
    with op.batch_alter_table("mcp_servers") as batch_op:
        batch_op.add_column(sa.Column("group_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_mcp_servers_groups",
            "groups",
            ["group_id"],
            ["id"],
        )

    # Best-effort restore: collapse the association table back to a single group
    # per server (lowest group_id wins).
    op.execute(
        "UPDATE mcp_servers SET group_id = ("
        "SELECT MIN(group_id) FROM server_groups WHERE server_groups.server_id = mcp_servers.id"
        ")"
    )

    op.drop_table("server_groups")
