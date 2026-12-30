"""Unit tests for turning access rules into permissions."""

from __future__ import annotations

import pytest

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
        [rule("user", SsoGrant(group_id=10, can_edit=True), SsoGrant(server_id=5, can_edit=False))],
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
            rule("viewer", SsoGrant(server_id=1, can_edit=False)),
            rule("user", SsoGrant(server_id=2, can_edit=True)),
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


def test_one_admin_rule_is_enough() -> None:
    assert Access.from_rules("ana", 1, [rule("viewer", everything="view"), rule("admin")]).is_admin


def test_viewers_can_never_get_edit_rights() -> None:
    write = SsoRuleWrite.model_validate(
        {
            "kind": "group",
            "value": " staff ",
            "role": "viewer",
            "everything": "edit",
            "servers": [{"id": 1, "can_edit": True}],
        }
    )
    assert write.value == "staff"
    assert write.everything == "view"
    assert not write.servers[0].can_edit


@pytest.mark.parametrize(
    "rule_input",
    [
        {"kind": "group", "value": "staff", "role": "user"},  # access to nothing
        {"kind": "group", "value": "  ", "role": "admin"},
        {"kind": "email", "value": "example.com", "role": "admin"},
        {"kind": "email", "value": "@example.com", "role": "admin"},
    ],
)
def test_rejects_meaningless_rules(rule_input: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        SsoRuleWrite.model_validate(rule_input)


def test_issuer_can_be_pasted_as_the_discovery_address() -> None:
    issuer = "https://auth.test/application/o/mcp"
    assert normalize_issuer_url(f"{issuer}/") == issuer
    assert normalize_issuer_url(f"{issuer}/.well-known/openid-configuration") == issuer
    for bad in ("auth.test", "https://auth.test:99999", "https://me:pw@auth.test", "https://auth.test?a=b"):
        with pytest.raises(ValueError, match=r"address|Port"):
            normalize_issuer_url(bad)
