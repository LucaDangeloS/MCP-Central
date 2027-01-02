"""E2E tests for which endpoints need an API key, and who gets to see those that do."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from httpx import AsyncClient

from hub.mcp.router import McpRouter

Headers = dict[str, str]
SERVERS = ("open", "flagged", "keyed", "grouped", "mixed")


class Hub:
    """Servers and groups that are public or need a key, each for a different reason.

    `grouped` is in the group `closed`; `mixed` and `open` are in the public group `shared`.
    """

    def __init__(self, client: AsyncClient, admin: Headers) -> None:
        self.client, self.admin = client, admin
        self.ids: dict[str, int] = {}

    async def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        resp = await self.client.request(
            method, f"/api/v1/{path}", headers=self.admin, json=body
        )
        assert resp.status_code < 300, resp.text
        return resp.json()["data"] if resp.content else None

    async def key(self, name: str) -> dict[str, Any]:
        scope = "group_id" if name in ("closed", "shared") else "server_id"
        return await self.call("POST", "keys", {"label": name, scope: self.ids[name]})

    async def discover(self, key: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {key['plaintext_key']}"} if key else {}
        resp = await self.client.get("/.well-known/mcp-central.json", headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.json()


def names(entries: list[dict[str, Any]]) -> set[str]:
    return {entry["name"] for entry in entries}


@pytest.fixture
async def hub(
    client: AsyncClient, auth_headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> Hub:
    made = Hub(client, auth_headers)
    for name, body in (("closed", {"require_api_key": True}), ("shared", {})):
        made.ids[name] = (await made.call("POST", "groups", {"name": name, **body}))["id"]
    groups = {"grouped": ["closed"], "mixed": ["shared"], "open": ["shared"]}
    for name in SERVERS:
        ids = [made.ids[group] for group in groups.get(name, [])]
        body = {"name": name, "path": name, "group_ids": ids}
        made.ids[name] = (await made.call("POST", "servers", body))["id"]
    for name in ("flagged", "mixed"):
        await made.call("PATCH", f"servers/{name}", {"require_api_key": True})
    await made.call(
        "PATCH", "groups/shared", {"hidden_tools": ["open__secret", "mixed__secret"]}
    )
    await made.key("keyed")
    manager = MagicMock()
    manager.list_running.return_value = list(SERVERS)
    manager._mcp_router = McpRouter(manager)
    for name in SERVERS:
        manager._mcp_router.register_tools(name, [{"name": "run"}, {"name": "secret"}])
    monkeypatch.setattr("hub.mcp.proxy.get_process_manager", lambda: manager)
    return made


async def test_without_a_key_only_public_endpoints_are_listed(hub: Hub) -> None:
    found = await hub.discover()
    assert names(found["servers"]) == {"open"}
    assert names(found["groups"]) == {"shared"}
    assert found["endpoints"]["global"]["public_servers"] == ["open"]
    # Nor mentioned anywhere else, such as in the tools of a public group
    for hidden in ("flagged", "keyed", "grouped", "mixed", "closed"):
        assert hidden not in str(found)


@pytest.mark.parametrize(
    ("scope", "servers", "groups"),
    [
        ("keyed", {"open", "keyed"}, {"shared"}),
        ("grouped", {"open", "grouped"}, {"shared"}),
        ("closed", {"open", "grouped"}, {"shared", "closed"}),
        ("shared", {"open", "mixed"}, {"shared"}),
    ],
)
async def test_a_key_adds_what_it_opens(
    hub: Hub, scope: str, servers: set[str], groups: set[str]
) -> None:
    found = await hub.discover(await hub.key(scope))
    assert names(found["servers"]) == servers
    assert names(found["groups"]) == groups
    # A server's own key does not reveal the closed group it is in
    grouped = [entry["groups"] for entry in found["servers"] if entry["name"] == "grouped"]
    assert grouped == ([] if scope in ("keyed", "shared") else [["closed"] * (scope == "closed")])
    shared = next(entry for entry in found["groups"] if entry["name"] == "shared")
    expected = {"open__run", "mixed__run"} if scope == "shared" else {"open__run"}
    assert names(shared["tools"]) == expected


async def test_discovery_matches_what_the_endpoint_offers(hub: Hub, client: AsyncClient) -> None:
    list_tools = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for key in (None, await hub.key("closed"), await hub.key("keyed")):
        headers = {"Authorization": f"Bearer {key['plaintext_key']}"} if key else {}
        offered = (await client.post("/mcp", headers=headers, json=list_tools)).json()
        found = await hub.discover(key)
        listed = {tool["name"] for entry in found["servers"] for tool in entry["tools"]}
        assert names(offered["result"]["tools"]) == listed
        assert "open__run" in listed
        assert ("grouped__run" in listed) is (key is not None and key["label"] == "closed")


async def test_an_invalid_key_is_refused(hub: Hub, client: AsyncClient) -> None:
    resp = await client.get(
        "/.well-known/mcp-central.json", headers={"Authorization": "Bearer wrong"}
    )
    assert resp.status_code == 401


@pytest.mark.parametrize("setting", [False, True])
@pytest.mark.parametrize(("name", "path"), [("open", "servers/open"), ("shared", "groups/shared")])
async def test_keys_turn_the_requirement_on_and_their_removal_restores_it(
    hub: Hub, client: AsyncClient, name: str, path: str, setting: bool
) -> None:
    await hub.call("PATCH", path, {"require_api_key": setting})
    endpoint = "/mcp/server/open" if name == "open" else "/mcp/shared"
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    async def check(required: bool, count: int) -> None:
        data = await hub.call("GET", path)
        assert (data["api_key_required"], data["api_key_count"]) == (required, count)
        assert data["require_api_key"] is setting
        assert (await client.post(endpoint, json=ping)).status_code == (401 if required else 200)

    await check(setting, 0)
    first, second = await hub.key(name), await hub.key(name)
    await check(True, 2)
    # Saving other settings meanwhile must not make the requirement permanent
    await hub.call("PATCH", path, {"description": "changed"})
    await hub.call("DELETE", f"keys/{first['id']}")
    await check(True, 1)
    await hub.call("DELETE", f"keys/{second['id']}")
    await check(setting, 0)


async def test_a_group_passes_its_requirement_on(hub: Hub) -> None:
    async def server() -> tuple[bool, int]:
        data = await hub.call("GET", "servers/open")
        return data["api_key_required"], data["api_key_count"]

    assert await server() == (False, 0)
    key = await hub.key("shared")
    assert await server() == (True, 0)
    listed = {item["name"]: item["api_key_required"] for item in await hub.call("GET", "servers")}
    assert listed == dict.fromkeys(SERVERS, True)
    await hub.call("DELETE", f"keys/{key['id']}")
    assert await server() == (False, 0)
