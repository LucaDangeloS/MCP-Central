"""What a signed-in person may see and change."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, or_, true

from hub.models.group import Group
from hub.models.server import McpServer
from hub.models.sso import Role, SsoRule

_ROLE_ORDER = (Role.viewer, Role.user, Role.admin)


@dataclass(frozen=True)
class Access:
    """A role plus the groups and servers it applies to. Editing always includes viewing."""

    username: str
    role: Role
    user_id: int | None = None  # None for the password admin
    view_all: bool = False
    edit_all: bool = False
    view_groups: frozenset[int] = field(default_factory=frozenset)
    edit_groups: frozenset[int] = field(default_factory=frozenset)
    view_servers: frozenset[int] = field(default_factory=frozenset)
    edit_servers: frozenset[int] = field(default_factory=frozenset)

    @classmethod
    def admin(cls, username: str, user_id: int | None = None) -> Access:
        return cls(username, Role.admin, user_id, view_all=True, edit_all=True)

    @classmethod
    def from_rules(cls, username: str, user_id: int | None, rules: Iterable[SsoRule]) -> Access:
        """Combine matching rules: the highest role, and everything any of them gives access to."""
        rules = list(rules)
        role = max((Role(rule.role) for rule in rules), key=_ROLE_ORDER.index)
        if role is Role.admin:
            return cls.admin(username, user_id)
        grants = [grant for rule in rules for grant in rule.grants]
        return cls(
            username,
            role,
            user_id,
            view_all=any(rule.everything != "none" for rule in rules),
            edit_all=any(rule.everything == "edit" for rule in rules),
            view_groups=frozenset(g.group_id for g in grants if g.group_id is not None),
            edit_groups=frozenset(
                g.group_id for g in grants if g.group_id is not None and g.can_edit
            ),
            view_servers=frozenset(g.server_id for g in grants if g.server_id is not None),
            edit_servers=frozenset(
                g.server_id for g in grants if g.server_id is not None and g.can_edit
            ),
        )

    @property
    def is_admin(self) -> bool:
        return self.role is Role.admin

    def can_view_group(self, group_id: int) -> bool:
        return self.view_all or group_id in self.view_groups

    def can_edit_group(self, group_id: int) -> bool:
        return self.edit_all or group_id in self.edit_groups

    def can_view_server(self, server: McpServer) -> bool:
        return (
            self.view_all
            or server.id in self.view_servers
            or not self.view_groups.isdisjoint(server.group_ids)
        )

    def can_edit_server(self, server: McpServer) -> bool:
        return (
            self.edit_all
            or server.id in self.edit_servers
            or not self.edit_groups.isdisjoint(server.group_ids)
        )

    def visible_servers(self) -> ColumnElement[bool]:
        """The same rule as ``can_view_server``, as a query condition."""
        if self.view_all:
            return true()
        return or_(
            McpServer.id.in_(self.view_servers),
            McpServer.groups.any(Group.id.in_(self.view_groups)),
        )

    def visible_groups(self) -> ColumnElement[bool]:
        return true() if self.view_all else Group.id.in_(self.view_groups)
