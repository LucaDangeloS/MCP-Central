"""What a signed-in person may see and change."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, and_, false, not_, or_, true

from hub.models.group import Group
from hub.models.server import McpServer
from hub.models.sso import Level, Role, SsoRule

_ROLE_ORDER = (Role.viewer, Role.user, Role.admin)


@dataclass(frozen=True)
class Scope:
    """What one rule allows. The most specific setting counts: server, then group, then everything.

    If a server is in several groups with different settings, a restriction beats the rest.
    """

    everything: Level = Level.none
    groups: Mapping[int, Level] = field(default_factory=dict)
    servers: Mapping[int, Level] = field(default_factory=dict)

    @classmethod
    def from_rule(cls, rule: SsoRule) -> Scope:
        return cls(
            Level(rule.everything),
            {g.group_id: Level(g.level) for g in rule.grants if g.group_id is not None},
            {g.server_id: Level(g.level) for g in rule.grants if g.server_id is not None},
        )

    def group_level(self, group_id: int) -> Level:
        return self.groups.get(group_id, self.everything)

    def server_level(self, server: McpServer) -> Level:
        if server.id in self.servers:
            return self.servers[server.id]
        levels = [self.groups[gid] for gid in server.group_ids if gid in self.groups]
        restrictions = [
            level
            for level in levels
            if level is Level.none or level.rank < self.everything.rank
        ]
        if restrictions:
            return min(restrictions, key=lambda level: level.rank)
        return max([self.everything, *levels], key=lambda level: level.rank)

    def visible_servers(self) -> ColumnElement[bool]:
        """Servers whose ``server_level`` is at least view, as a query condition."""
        hidden_groups = [gid for gid, level in self.groups.items() if level is Level.none]
        shown_groups = [gid for gid, level in self.groups.items() if level is not Level.none]
        hidden = [sid for sid, level in self.servers.items() if level is Level.none]
        shown = [sid for sid, level in self.servers.items() if level is not Level.none]
        return or_(
            McpServer.id.in_(shown),
            and_(
                McpServer.id.not_in(hidden),
                not_(McpServer.groups.any(Group.id.in_(hidden_groups))),
                true()
                if self.everything is not Level.none
                else McpServer.groups.any(Group.id.in_(shown_groups)),
            ),
        )

    def visible_groups(self) -> ColumnElement[bool]:
        hidden = [gid for gid, level in self.groups.items() if level is Level.none]
        shown = [gid for gid, level in self.groups.items() if level is not Level.none]
        return Group.id.in_(shown) if self.everything is Level.none else Group.id.not_in(hidden)


@dataclass(frozen=True)
class Access:
    """A role plus what it applies to. Editing always includes viewing."""

    username: str
    role: Role
    user_id: int | None = None  # None for the password admin
    # One per matching rule. They add up, so a restriction only limits the rule it belongs to.
    scopes: tuple[Scope, ...] = ()

    @classmethod
    def admin(cls, username: str, user_id: int | None = None) -> Access:
        return cls(username, Role.admin, user_id, (Scope(Level.edit),))

    @classmethod
    def from_rules(cls, username: str, user_id: int | None, rules: Iterable[SsoRule]) -> Access:
        """Combine matching rules: the highest role, and everything any of them gives access to."""
        rules = list(rules)
        role = max((Role(rule.role) for rule in rules), key=_ROLE_ORDER.index)
        if role is Role.admin:
            return cls.admin(username, user_id)
        return cls(username, role, user_id, tuple(Scope.from_rule(rule) for rule in rules))

    @property
    def is_admin(self) -> bool:
        return self.role is Role.admin

    def can_view_group(self, group_id: int) -> bool:
        return any(scope.group_level(group_id) is not Level.none for scope in self.scopes)

    def can_edit_group(self, group_id: int) -> bool:
        return any(scope.group_level(group_id) is Level.edit for scope in self.scopes)

    def can_view_server(self, server: McpServer) -> bool:
        return any(scope.server_level(server) is not Level.none for scope in self.scopes)

    def can_edit_server(self, server: McpServer) -> bool:
        return any(scope.server_level(server) is Level.edit for scope in self.scopes)

    def visible_servers(self) -> ColumnElement[bool]:
        """The same rule as ``can_view_server``, as a query condition."""
        return or_(false(), *(scope.visible_servers() for scope in self.scopes))

    def visible_groups(self) -> ColumnElement[bool]:
        return or_(false(), *(scope.visible_groups() for scope in self.scopes))
