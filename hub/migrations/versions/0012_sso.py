"""Add single sign-on settings, access rules, users and API key owners."""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"


def _timestamps() -> list[sa.Column[Any]]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
        for name in ("created_at", "updated_at")
    ]


def upgrade() -> None:
    op.create_table(
        "sso_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("display_name", sa.String(64), nullable=False),
        sa.Column("issuer_url", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_secret", sa.Text(), nullable=True),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("groups_claim", sa.String(128), nullable=False),
        sa.Column("trust_email", sa.Boolean(), nullable=False),
        *_timestamps(),
    )
    op.create_table(
        "sso_rules",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("value", sa.String(320), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("everything", sa.String(8), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("kind", "value", name="uq_sso_rules_kind_value"),
    )
    op.create_table(
        "sso_grants",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "rule_id",
            sa.Integer(),
            sa.ForeignKey("sso_rules.id", name="fk_sso_grants_sso_rules", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "group_id",
            sa.Integer(),
            sa.ForeignKey("groups.id", name="fk_sso_grants_groups", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "server_id",
            sa.Integer(),
            sa.ForeignKey("mcp_servers.id", name="fk_sso_grants_mcp_servers", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("can_edit", sa.Boolean(), nullable=False),
        *_timestamps(),
    )
    for column in ("rule_id", "group_id", "server_id"):
        op.create_index(f"ix_sso_grants_{column}", "sso_grants", [column])
    op.create_table(
        "sso_users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("email_verified", sa.Boolean(), nullable=False),
        sa.Column("groups", sa.Text(), nullable=False),
        sa.Column("blocked", sa.Boolean(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("issuer", "subject", name="uq_sso_users_issuer_subject"),
    )
    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_api_keys_sso_users", "sso_users", ["owner_id"], ["id"])
        batch_op.create_index("ix_api_keys_owner_id", ["owner_id"])


def downgrade() -> None:
    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.drop_index("ix_api_keys_owner_id")
        batch_op.drop_constraint("fk_api_keys_sso_users", type_="foreignkey")
        batch_op.drop_column("owner_id")
    for table in ("sso_users", "sso_grants", "sso_rules", "sso_settings"):
        op.drop_table(table)
