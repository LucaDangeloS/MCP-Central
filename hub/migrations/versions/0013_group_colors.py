"""Give every group a color, spreading the palette over the existing ones."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"

_COLORS = (
    "blue",
    "orange",
    "green",
    "purple",
    "pink",
    "teal",
    "yellow",
    "red",
    "lime",
    "gray",
)


def upgrade() -> None:
    op.add_column(
        "groups", sa.Column("color", sa.String(16), nullable=False, server_default=_COLORS[0])
    )
    groups = sa.table("groups", sa.column("id", sa.Integer), sa.column("color", sa.String))
    connection = op.get_bind()
    ids = connection.scalars(sa.select(groups.c.id).order_by(groups.c.id)).all()
    for position, group_id in enumerate(ids):
        color = _COLORS[position % len(_COLORS)]
        connection.execute(groups.update().where(groups.c.id == group_id).values(color=color))


def downgrade() -> None:
    op.drop_column("groups", "color")
