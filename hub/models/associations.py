"""Association tables for many-to-many relationships."""

from __future__ import annotations

from sqlalchemy import Column, ForeignKey, Integer, Table

from hub.database import Base

# Many-to-many: an MCP server can belong to multiple groups, and a group can
# contain multiple servers.
server_groups = Table(
    "server_groups",
    Base.metadata,
    Column(
        "server_id",
        Integer,
        ForeignKey("mcp_servers.id", name="fk_server_groups_mcp_servers", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "group_id",
        Integer,
        ForeignKey("groups.id", name="fk_server_groups_groups", ondelete="CASCADE"),
        primary_key=True,
    ),
)
