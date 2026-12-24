"""Move Git update settings from environment variables to the database."""

import os
from typing import Any

import sqlalchemy as sa
from alembic import op

from hub.process.remote import encrypt_upstream_token

revision = "0011"
down_revision = "0010"

_COLUMNS: tuple[sa.Column[Any], ...] = (
    sa.Column("git_sync", sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column("git_url", sa.Text(), nullable=True),
    sa.Column("git_commit", sa.String(64), nullable=True),
    sa.Column("git_commit_message", sa.Text(), nullable=True),
    sa.Column("git_latest_commit", sa.String(64), nullable=True),
    sa.Column("git_checked_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("git_error", sa.Text(), nullable=True),
)


def upgrade() -> None:
    settings = op.create_table(
        "git_sync_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("enabled_for_new_servers", sa.Boolean(), nullable=False),
        sa.Column("detect_repository", sa.Boolean(), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("repositories_url", sa.Text(), nullable=False),
        sa.Column("branch", sa.String(255), nullable=False),
        sa.Column("token", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    for column in _COLUMNS:
        op.add_column("mcp_servers", column.copy())

    # Carry over the environment settings that the admin UI replaces.
    url = os.environ.get("GIT_SYNC_URL", "").rstrip("/")
    owner = os.environ.get("GIT_SYNC_OWNER", "")
    token = os.environ.get("GIT_SYNC_TOKEN", "")
    seconds = float(os.environ.get("GIT_SYNC_INTERVAL_SECONDS") or 300)
    op.bulk_insert(
        settings,
        [
            {
                "id": 1,
                "enabled": True,
                "enabled_for_new_servers": False,
                "detect_repository": True,
                "interval_minutes": min(1440, max(1, round(seconds / 60))),
                "repositories_url": f"{url}/{owner}" if url and owner else "",
                "branch": os.environ.get("GIT_SYNC_BRANCH") or "main",
                "token": encrypt_upstream_token(token) if token else None,
            }
        ],
    )
    servers = sa.table("mcp_servers", sa.column("name"), sa.column("git_sync"))
    names = [name.strip() for name in os.environ.get("GIT_SYNC_SERVERS", "").split(",")]
    op.execute(servers.update().where(servers.c.name.in_(names)).values(git_sync=True))


def downgrade() -> None:
    for column in reversed(_COLUMNS):
        op.drop_column("mcp_servers", column.name)
    op.drop_table("git_sync_settings")
