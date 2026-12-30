"""Let remote servers receive their token in another header than Authorization."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    op.add_column(
        "mcp_servers",
        sa.Column(
            "upstream_token_header",
            sa.String(128),
            nullable=False,
            server_default="Authorization",
        ),
    )


def downgrade() -> None:
    op.drop_column("mcp_servers", "upstream_token_header")
