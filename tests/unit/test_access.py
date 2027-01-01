"""Unit tests for turning access rules into permissions."""

from __future__ import annotations

import random

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.auth.access import Access
from hub.models.group import Group
from hub.models.server import McpServer
from hub.models.sso import Role, SsoGrant, SsoRule, SsoRuleWrite, normalize_issuer_url


def rule(role: str, *grants: SsoGrant, everything: str = "none") -> SsoRule:
    return SsoRule(kind="group", value="x", role=role, everything=everything, grants=list(grants))


def server(server_id: int, *group_ids: int) -> McpServer:
    return McpServer(id=server_id, groups=[Group(id=group_id) for group_id in group_ids])


def test_grants_cover_only_the_named_servers_and_groups() -> None:
    access = Access.from_rules(
        "ana",
        1,
        [rule("user", SsoGrant(group_id=10, level="edit"), SsoGrant(server_id=5, level="view"))],
    )
    assert access.can_edit_server(server(1, 10))
    assert access.can_view_server(server(5))
    assert not access.can_edit_server(server(5))
    assert not access.can_view_server(server(6, 11))
    assert access.can_edit_group(10)
    assert not access.can_view_group(11)


def test_rules_add_up_without_spreading_edit_rights() -> None:
    access = Access.from_rules(
        "ana",
        1,
        [
            rule("viewer", SsoGrant(server_id=1, level="view")),
            rule("user", SsoGrant(server_id=2, level="edit")),
        ],
    )
    assert access.role is Role.user
    assert access.can_view_server(server(1))
    assert not access.can_edit_server(server(1))
    assert access.can_edit_server(server(2))


def test_everything_includes_future_servers() -> None:
    access = Access.from_rules("ana", 1, [rule("viewer", everything="view")])
    assert access.can_view_server(server(999))
    assert not access.can_edit_server(server(999))
    assert not access.is_admin


@pytest.mark.parametrize(
    ("everything", "groups", "own", "expected"),
    [
        ("view", {10: "none"}, None, "none"),  # the restricted group
        ("view", {11: "none"}, None, "view"),  # a restriction elsewhere
        ("edit", {10: "view"}, None, "view"),
        ("view", {10: "edit"}, None, "edit"),
        ("view", {10: "none", 20: "edit"}, None, "none"),  # in both: the restriction counts
        ("edit", {10: "view", 20: "edit"}, None, "view"),
        ("none", {10: "view", 20: "edit"}, None, "edit"),  # nothing restricted, so it adds up
        ("none", {10: "none", 20: "edit"}, None, "none"),
        ("view", {10: "none"}, "view", "view"),  # the server's own setting comes first
        ("none", {10: "edit"}, "none", "none"),
        ("edit", {}, "view", "view"),
    ],
)
def test_the_most_specific_setting_counts(
    everything: str, groups: dict[int, str], own: str | None, expected: str
) -> None:
    grants = [SsoGrant(group_id=gid, level=level) for gid, level in groups.items()]
    if own:
        grants.append(SsoGrant(server_id=1, level=own))
    access = Access.from_rules("ana", 1, [rule("user", *grants, everything=everything)])
    in_both = server(1, 10, 20)
    assert access.can_view_server(in_both) is (expected != "none")
    assert access.can_edit_server(in_both) is (expected == "edit")


def test_a_restriction_only_limits_its_own_rule() -> None:
    limited = rule("viewer", SsoGrant(group_id=10, level="none"), everything="view")
    assert not Access.from_rules("ana", 1, [limited]).can_view_group(10)
    team = rule("viewer", SsoGrant(group_id=10, level="view"))
    both = Access.from_rules("ana", 1, [limited, team])
    assert both.can_view_group(10)
    assert both.can_view_server(server(1, 10))


async def test_lists_and_single_checks_agree(db_session: AsyncSession) -> None:
    """The query for lists and the check for one server are written twice; compare them."""
    groups = [Group(name=f"group-{i}") for i in range(3)]
    servers = [
        McpServer(name=f"s{i}", path="x", groups=[g for n, g in enumerate(groups) if i >> n & 1])
        for i in range(8)
    ]
    db_session.add_all([*groups, *servers])
    await db_session.flush()
    pick = random.Random(1)
    levels = ["none", "view", "edit"]

    def random_rule() -> SsoRule:
        grants = [
            SsoGrant(group_id=g.id, level=pick.choice(levels))
            for g in groups
            if pick.random() < 0.5
        ]
        grants += [
            SsoGrant(server_id=s.id, level=pick.choice(levels))
            for s in servers
            if pick.random() < 0.2
        ]
        return rule("user", *grants, everything=pick.choice(levels))

    for _ in range(300):
        rules = [random_rule() for _ in range(pick.choice([1, 1, 2]))]
        access = Access.from_rules("ana", 1, rules)
        query = select(McpServer.name).where(access.visible_servers())
        listed = set(await db_session.scalars(query))
        assert listed == {s.name for s in servers if access.can_view_server(s)}
        listed = set(await db_session.scalars(select(Group.name).where(access.visible_groups())))
        assert listed == {g.name for g in groups if access.can_view_group(g.id)}


def test_one_admin_rule_is_enough() -> None:
    assert Access.from_rules("ana", 1, [rule("viewer", everything="view"), rule("admin")]).is_admin


def test_viewers_can_never_get_edit_rights() -> None:
    write = SsoRuleWrite.model_validate(
        {
            "kind": "group",
            "value": " staff ",
            "role": "viewer",
            "everything": "edit",
            "servers": [{"id": 1, "level": "edit"}],
        }
    )
    assert write.value == "staff"
    assert write.everything == "view"
    assert write.servers[0].level == "view"


@pytest.mark.parametrize(
    "rule_input",
    [
        {"kind": "group", "value": "staff", "role": "user"},  # access to nothing
        {
            "kind": "group",
            "value": "staff",
            "role": "user",
            "groups": [{"id": 1, "level": "none"}],
        },
        {"kind": "group", "value": "  ", "role": "admin"},
        {"kind": "email", "value": "example.com", "role": "admin"},
        {"kind": "email", "value": "@example.com", "role": "admin"},
    ],
)
def test_rejects_meaningless_rules(rule_input: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        SsoRuleWrite.model_validate(rule_input)


def test_issuer_can_be_pasted_as_the_discovery_address() -> None:
    issuer = "https://auth.test/application/o/mcp"
    assert normalize_issuer_url(f"{issuer}/") == issuer
    assert normalize_issuer_url(f"{issuer}/.well-known/openid-configuration") == issuer
    for bad in ("auth.test", "https://auth.test:99999", "https://me:pw@auth.test", "https://auth.test?a=b"):
        with pytest.raises(ValueError, match=r"address|Port"):
            normalize_issuer_url(bad)
