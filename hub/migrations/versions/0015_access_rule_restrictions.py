"""Let access rules restrict single groups and servers."""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"


def upgrade() -> None:
    op.add_column(
        "sso_grants", sa.Column("level", sa.String(8), nullable=False, server_default="view")
    )
    op.execute("UPDATE sso_grants SET level = 'edit' WHERE can_edit")
    op.drop_column("sso_grants", "can_edit")


def downgrade() -> None:
    # The old version cannot restrict, so these rules would suddenly give more access than intended.
    # Take their access away instead; an admin can set them up again.
    op.execute(
        "UPDATE sso_rules SET everything = 'view' WHERE everything = 'edit' "
        "AND id IN (SELECT rule_id FROM sso_grants WHERE level = 'view')"
    )
    op.execute(
        "UPDATE sso_rules SET everything = 'none' "
        "WHERE id IN (SELECT rule_id FROM sso_grants WHERE level = 'none')"
    )
    op.execute(
        "DELETE FROM sso_grants "
        "WHERE rule_id IN (SELECT rule_id FROM sso_grants WHERE level = 'none')"
    )
    op.add_column(
        "sso_grants",
        sa.Column("can_edit", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("UPDATE sso_grants SET can_edit = 1 WHERE level = 'edit'")
    op.drop_column("sso_grants", "level")
