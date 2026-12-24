"""Add remote server configuration and API key usage timestamps."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.add_column("mcp_servers", sa.Column("upstream_url", sa.Text(), nullable=True))
    op.add_column("mcp_servers", sa.Column("upstream_transport", sa.String(32), nullable=True))
    op.add_column("mcp_servers", sa.Column("upstream_token", sa.Text(), nullable=True))
    op.add_column(
        "mcp_servers", sa.Column("rate_limit_rpm", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "mcp_servers",
        sa.Column("require_api_key", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("api_keys", sa.Column("last_used_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("api_keys", "last_used_at")
    for column in (
        "require_api_key",
        "rate_limit_rpm",
        "upstream_token",
        "upstream_transport",
        "upstream_url",
    ):
        op.drop_column("mcp_servers", column)
