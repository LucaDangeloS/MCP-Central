"""E2E tests for what viewers and users can reach."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api import logs
from hub.auth.admin import create_access_token
from hub.main import create_app
from hub.models.log_entry import LogEntry
from hub.models.sso import SsoUser
from hub.models.tool_call import ToolCallCount
from tests.sso import FakeProvider, Headers, add_rule, connect, sign_in

# Every route that someone other than an admin may use. All others must refuse them.
OPEN_ROUTES = {
    "GET /api/v1/auth/me",
    "GET /api/v1/auth/options",
    "GET /api/v1/auth/sso/callback",
    "GET /api/v1/auth/sso/login",
    "GET /api/v1/config",
    "GET /api/v1/groups",
    "GET /api/v1/groups/{name}",
    "GET /api/v1/keys",
    "GET /api/v1/logs",
    "GET /api/v1/logs/stream",
    "GET /api/v1/servers",
    "GET /api/v1/servers/{name}",
    "GET /api/v1/servers/{name}/tools",
    "GET /api/v1/stats",
    "GET /api/v1/stats/health",
    "PATCH /api/v1/groups/{name}",
    "PATCH /api/v1/servers/{name}",
    "DELETE /api/v1/keys/{key_id}",
    "POST /api/v1/auth/sso/session",
    "POST /api/v1/auth/token",
    "POST /api/v1/keys",
    "POST /api/v1/servers/{name}/restart",
    "POST /api/v1/servers/{name}/start",
    "POST /api/v1/servers/{name}/stop",
}


def admin_routes() -> list[str]:
    return sorted(
        f"{method} {route.path}"
        for route in create_app().routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/v1")
        for method in route.methods
        if f"{method} {route.path}" not in OPEN_ROUTES
    )


class Hub:
    """Two groups and three servers: `alpha` in `red`, `beta` in `blue`, `gamma` in neither."""

    def __init__(self, client: AsyncClient, admin: Headers, provider: FakeProvider) -> None:
        self.client, self.admin, self.provider = client, admin, provider
        self.groups: dict[str, int] = {}
        self.servers: dict[str, int] = {}

    async def fill(self) -> None:
        for name in ("red-team", "blue-team"):
            resp = await self.client.post(
                "/api/v1/groups", headers=self.admin, json={"name": name}
            )
            self.groups[name] = resp.json()["data"]["id"]
        for name, groups in (
            ("alpha", ["red-team"]),
            ("beta", ["blue-team"]),
            ("gamma", []),
        ):
            resp = await self.client.post(
                "/api/v1/servers",
                headers=self.admin,
                json={
                    "name": name,
                    "path": name,
                    "env_vars": {"API_TOKEN": "very-secret"},
                    "launch_args": ["--key=very-secret"],
                    "group_ids": [self.groups[group] for group in groups],
                },
            )
            assert resp.status_code == 201, resp.text
            self.servers[name] = resp.json()["data"]["id"]
        await connect(self.client, self.admin)

    async def person(self, name: str, role: str, **scope: Any) -> Headers:
        await add_rule(self.client, self.admin, f"{name}-group", role, **scope)
        return await sign_in(self.client, self.provider, name, f"{name}-group")


@pytest.fixture
async def hub(client: AsyncClient, auth_headers: Headers, provider: FakeProvider) -> Hub:
    made = Hub(client, auth_headers, provider)
    await made.fill()
    return made


@pytest.mark.parametrize("role", ["viewer", "user"])
async def test_everything_not_listed_as_open_is_for_admins(
    hub: Hub, client: AsyncClient, role: str
) -> None:
    someone = await hub.person("ana", role, everything="edit")
    routes = admin_routes()
    assert len(routes) > 15
    for route in routes:
        method, path = route.split(" ")
        url = re.sub(r"{(\w+)}", lambda m: "alpha" if m[1] == "name" else "1", path)
        resp = await client.request(method, url, headers=someone)
        assert resp.status_code == 403, f"{route} answered {resp.status_code}"


async def test_lists_only_show_the_scope(hub: Hub, client: AsyncClient) -> None:
    ana = await hub.person(
        "ana",
        "viewer",
        groups=[{"id": hub.groups["red-team"], "level": "view"}],
        servers=[{"id": hub.servers["gamma"], "level": "view"}],
    )
    servers = (await client.get("/api/v1/servers", headers=ana)).json()
    assert {item["name"] for item in servers["data"]} == {"alpha", "gamma"}
    assert servers["meta"]["total"] == 2
    groups = (await client.get("/api/v1/groups", headers=ana)).json()
    assert [item["name"] for item in groups["data"]] == ["red-team"]
    assert groups["meta"]["total"] == 1
    stats = (await client.get("/api/v1/stats", headers=ana)).json()["data"]
    assert stats["servers"]["total"] == 2
    for hidden in ("/api/v1/servers/beta", "/api/v1/groups/blue-team"):
        assert (await client.get(hidden, headers=ana)).status_code == 404
        assert (await client.patch(hidden, headers=ana, json={})).status_code == 404


async def test_everything_except_one_group(hub: Hub, client: AsyncClient) -> None:
    ana = await hub.person(
        "ana",
        "viewer",
        everything="view",
        groups=[{"id": hub.groups["blue-team"], "level": "none"}],
    )
    servers = (await client.get("/api/v1/servers", headers=ana)).json()
    assert {item["name"] for item in servers["data"]} == {"alpha", "gamma"}
    groups = (await client.get("/api/v1/groups", headers=ana)).json()
    assert [item["name"] for item in groups["data"]] == ["red-team"]
    for hidden in ("/api/v1/servers/beta", "/api/v1/groups/blue-team"):
        assert (await client.get(hidden, headers=ana)).status_code == 404
    new = {"name": "delta", "path": "delta"}
    await client.post("/api/v1/servers", headers=hub.admin, json=new)
    assert (await client.get("/api/v1/servers/delta", headers=ana)).status_code == 200
    rule = (await client.get("/api/v1/sso/rules", headers=hub.admin)).json()["data"][0]
    assert rule["everything"] == "view"
    assert rule["groups"] == [{"id": hub.groups["blue-team"], "level": "none"}]


async def test_secrets_and_hidden_groups_are_removed(
    hub: Hub, client: AsyncClient
) -> None:
    ana = await hub.person(
        "ana", "user", servers=[{"id": hub.servers["alpha"], "level": "edit"}]
    )
    for resp in (
        await client.get("/api/v1/servers", headers=ana),
        await client.get("/api/v1/servers/alpha", headers=ana),
        await client.patch("/api/v1/servers/alpha", headers=ana, json={"description": "hi"}),
    ):
        assert resp.status_code == 200
        assert "very-secret" not in resp.text
        data = resp.json()["data"]
        data = data[0] if isinstance(data, list) else data
        assert data["env_vars"] == {"API_TOKEN": "***"}
        assert data["group_ids"] == []
        assert data["can_edit"] is True
    admin_view = await client.get("/api/v1/servers/alpha", headers=hub.admin)
    assert admin_view.json()["data"]["env_vars"] == {"API_TOKEN": "very-secret"}


async def test_the_address_of_a_remote_server_is_only_for_admins(
    hub: Hub, client: AsyncClient
) -> None:
    address = "https://upstream.example/mcp?key=in-the-url"
    remote = {"name": "remote-server", "remote": {"url": address}}
    resp = await client.post("/api/v1/servers", headers=hub.admin, json=remote)
    assert resp.json()["data"]["upstream_url"] == address
    ana = await hub.person("ana", "user", everything="edit")
    resp = await client.get("/api/v1/servers/remote-server", headers=ana)
    assert resp.json()["data"]["upstream_url"] is None


async def test_viewing_does_not_allow_changes(hub: Hub, client: AsyncClient) -> None:
    ana = await hub.person("ana", "viewer", everything="view")
    for url in ("/api/v1/servers/alpha", "/api/v1/groups/red-team"):
        resp = await client.patch(url, headers=ana, json={"description": "changed"})
        assert resp.status_code == 403
    for action in ("start", "stop", "restart"):
        resp = await client.post(f"/api/v1/servers/alpha/{action}", headers=ana)
        assert resp.status_code == 403
    assert (await client.get("/api/v1/keys", headers=ana)).status_code == 403


@pytest.mark.parametrize(
    "change",
    [
        {"env_vars": {"LD_PRELOAD": "/tmp/x.so"}},
        {"launch_command": "sh"},
        {"launch_args": ["-c", "id"]},
        {"entrypoint_module": "other"},
        {"git_url": "https://evil.test/me/repo"},
        {"git_sync": True},
        {"install_on_start": True},
        {"upstream_token": "x"},
        {"upstream_url": "https://evil.test/mcp"},
        {"upstream_transport": "sse"},
        {"upstream_token_header": "X-API-Key"},
        {"group_ids": []},
        {"require_api_key": False},
        {"description": "fine", "manifest_tools": []},
    ],
)
async def test_editors_cannot_change_code_secrets_or_access(
    hub: Hub, client: AsyncClient, change: dict[str, Any]
) -> None:
    ana = await hub.person("ana", "user", everything="edit")
    resp = await client.patch("/api/v1/servers/alpha", headers=ana, json=change)
    assert resp.status_code == 403
    after = (await client.get("/api/v1/servers/alpha", headers=hub.admin)).json()["data"]
    assert after["description"] == ""


async def test_editors_cannot_open_a_group(hub: Hub, client: AsyncClient) -> None:
    ana = await hub.person(
        "ana", "user", groups=[{"id": hub.groups["red-team"], "level": "edit"}]
    )
    url = "/api/v1/groups/red-team"
    resp = await client.patch(url, headers=ana, json={"require_api_key": False})
    assert resp.status_code == 403
    resp = await client.patch(url, headers=ana, json={"rate_limit_rpm": 5})
    assert resp.json()["data"]["rate_limit_rpm"] == 5


class TestLogs:
    async def test_queries_are_scoped(
        self, hub: Hub, client: AsyncClient, db_session: AsyncSession
    ) -> None:
        for name in ("alpha", "beta", "hub", "deleted-server"):
            db_session.add(LogEntry(server_name=name, message=name, raw=name, level="error"))
            db_session.add(ToolCallCount(server_name=name, tool_name="search", call_count=3))
        await db_session.commit()
        ana = await hub.person(
            "ana", "viewer", groups=[{"id": hub.groups["red-team"], "level": "view"}]
        )
        entries = (await client.get("/api/v1/logs", headers=ana)).json()
        assert [entry["server_name"] for entry in entries["data"]] == ["alpha"]
        assert entries["meta"]["total"] == 1
        entries = (await client.get("/api/v1/logs?server_name=beta", headers=ana)).json()
        assert entries["data"] == []
        resp = await client.get("/api/v1/logs/stream?server_name=beta", headers=ana)
        assert resp.status_code == 404
        stats = (await client.get("/api/v1/stats", headers=ana)).json()["data"]
        assert set(stats["logs"]["activity_last_24h"]) == {"alpha"}
        assert stats["logs"]["errors_last_hour"] == 1
        assert stats["tools"] == {"calls_by_server": {"alpha": 3}, "total_calls": 3}

    async def test_the_live_stream_is_scoped_and_notices_a_block(
        self,
        hub: Hub,
        client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        ana = await hub.person(
            "ana", "viewer", groups=[{"id": hub.groups["red-team"], "level": "view"}]
        )
        token = ana["Authorization"].removeprefix("Bearer ")
        stream = (await logs.stream_logs(token, db_session)).body_iterator

        async def next_line(publish: Callable[[], None]) -> Any:
            import asyncio

            waiting = asyncio.ensure_future(anext(stream))  # type: ignore[arg-type]
            await asyncio.sleep(0)
            publish()
            return await asyncio.wait_for(waiting, 5)

        def publish() -> None:
            logs.publish_log_line("beta", "hidden")
            logs.publish_log_line("hub", "hidden")
            logs.publish_log_line("alpha", "shown")

        line = await next_line(publish)
        assert json.loads(line.removeprefix("data: "))["line"] == "shown"

        from tests.conftest import _TestSession

        monkeypatch.setattr("hub.database.AsyncSessionLocal", _TestSession)
        async with _TestSession() as other:
            user = await other.get(SsoUser, 1)
            assert user is not None
            user.blocked = True
            await other.commit()
        monkeypatch.setattr(logs, "_ACCESS_CHECK_SECONDS", 0.0)
        # The running stream still has its old deadline; a new one starts with the short one.
        await stream.aclose()  # type: ignore[attr-defined]
        with pytest.raises(logs.HTTPException):
            await logs.stream_logs(token, db_session)

        user = await db_session.get(SsoUser, 1, populate_existing=True)
        assert user is not None
        user.blocked = False
        await db_session.commit()
        stream = (await logs.stream_logs(token, db_session)).body_iterator
        async with _TestSession() as other:
            blocked = await other.get(SsoUser, 1)
            assert blocked is not None
            blocked.blocked = True
            await other.commit()
        with pytest.raises(StopAsyncIteration):
            await next_line(publish)

    async def test_the_password_admin_still_gets_everything(self, db_session: AsyncSession) -> None:
        response = await logs.stream_logs(create_access_token("admin"), db_session)
        assert response.media_type == "text/event-stream"


class TestApiKeys:
    async def _key(self, client: AsyncClient, who: Headers, **scope: int) -> Any:
        return await client.post("/api/v1/keys", headers=who, json={"label": "mine", **scope})

    async def _works(self, client: AsyncClient, key: str, server: str = "alpha") -> int:
        resp = await client.post(
            f"/mcp/server/{server}",
            headers={"Authorization": f"Bearer {key}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        return resp.status_code

    async def test_users_manage_only_their_own(self, hub: Hub, client: AsyncClient) -> None:
        alpha = hub.servers["alpha"]
        admin_key = (await self._key(client, hub.admin, server_id=alpha)).json()["data"]
        assert admin_key["owner_name"] is None
        ana = await hub.person("ana", "user", servers=[{"id": alpha, "level": "view"}])
        assert (await self._key(client, ana, server_id=hub.servers["beta"])).status_code == 404
        resp = await self._key(client, ana, server_id=alpha)
        assert resp.status_code == 201
        assert resp.json()["data"]["owner_name"] == "ana"
        listed = (await client.get("/api/v1/keys", headers=ana)).json()["data"]
        assert [key["id"] for key in listed] == [resp.json()["data"]["id"]]
        other = await client.delete(f"/api/v1/keys/{admin_key['id']}", headers=ana)
        assert other.status_code == 404
        assert len((await client.get("/api/v1/keys", headers=hub.admin)).json()["data"]) == 2

    async def test_a_key_cannot_close_a_public_endpoint_for_others(
        self, hub: Hub, client: AsyncClient
    ) -> None:
        ana = await hub.person("ana", "user", everything="view")
        for scope in ({"server_id": hub.servers["gamma"]}, {"group_id": hub.groups["red-team"]}):
            assert (await self._key(client, ana, **scope)).status_code == 409

    async def test_deleting_the_last_personal_key_restores_the_setting(
        self, hub: Hub, client: AsyncClient
    ) -> None:
        gamma = hub.servers["gamma"]
        scope = {"servers": [{"id": gamma, "level": "edit"}]}
        ana = await hub.person("ana", "user", **scope)
        me = (await client.get("/api/v1/auth/me", headers=ana)).json()["data"]["user_id"]

        async def required() -> bool:
            resp = await client.get("/api/v1/servers/gamma", headers=hub.admin)
            return bool(resp.json()["data"]["api_key_required"])

        key = (await self._key(client, ana, server_id=gamma)).json()["data"]
        assert await required()
        await client.delete(f"/api/v1/keys/{key['id']}", headers=ana)
        assert not await required()
        await self._key(client, ana, server_id=gamma)
        assert await required()
        await client.delete(f"/api/v1/sso/users/{me}", headers=hub.admin)
        assert not await required()

    async def test_a_group_key_does_not_reach_a_restricted_server(
        self, hub: Hub, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`alpha` is also in the restricted group, `gamma` only in the allowed one."""
        red, blue = hub.groups["red-team"], hub.groups["blue-team"]
        for name, groups in (("alpha", [red, blue]), ("gamma", [red])):
            url = f"/api/v1/servers/{name}"
            await client.patch(url, headers=hub.admin, json={"group_ids": groups})
        admin_key = (await self._key(client, hub.admin, group_id=red)).json()["data"]
        ana = await hub.person(
            "ana", "user", everything="view", groups=[{"id": blue, "level": "none"}]
        )
        own_key = (await self._key(client, ana, group_id=red)).json()["data"]

        class Tools:
            def __init__(self) -> None:
                self._tool_registry = {name: [{"name": "run"}] for name in hub.servers}

            def get_all_namespaced_tools(
                self, group_server_names: list[str], hidden_tools: list[str]
            ) -> list[dict[str, str]]:
                return [{"name": name} for name in sorted(group_server_names)]

        manager = type("Manager", (), {"_mcp_router": Tools()})()
        monkeypatch.setattr("hub.mcp.proxy.get_process_manager", lambda: manager)

        async def reached(path: str, key: dict[str, Any]) -> list[str] | int:
            resp = await client.post(
                path,
                headers={"Authorization": f"Bearer {key['plaintext_key']}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            if resp.status_code != 200:
                return resp.status_code
            return [tool["name"] for tool in resp.json()["result"]["tools"]]

        assert await reached("/mcp/red-team", admin_key) == ["alpha", "gamma"]
        assert await reached("/mcp/red-team", own_key) == ["gamma"]
        # `beta` needs no key at all, so rules cannot keep anyone from it here.
        assert await reached("/mcp", admin_key) == ["alpha", "beta", "gamma"]
        assert await reached("/mcp", own_key) == ["beta", "gamma"]
        assert await reached("/mcp/server/alpha", admin_key) == ["alpha"]
        assert await reached("/mcp/server/alpha", own_key) == 403
        assert await reached("/mcp/server/gamma", own_key) == ["gamma"]

    async def test_a_key_dies_with_its_owners_access(self, hub: Hub, client: AsyncClient) -> None:
        alpha = hub.servers["alpha"]
        await self._key(client, hub.admin, server_id=alpha)
        ana = await hub.person("ana", "user", servers=[{"id": alpha, "level": "view"}])
        key = (await self._key(client, ana, server_id=alpha)).json()["data"]["plaintext_key"]
        me = (await client.get("/api/v1/auth/me", headers=ana)).json()["data"]["user_id"]
        rule = (await client.get("/api/v1/sso/rules", headers=hub.admin)).json()["data"][0]
        rule_url, user_url = f"/api/v1/sso/rules/{rule['id']}", f"/api/v1/sso/users/{me}"

        async def expect(code: int) -> None:
            # A ping needs no process manager unless it gets past the key check.
            try:
                assert await self._works(client, key) == code
            except RuntimeError:
                assert code == 200

        await expect(200)
        await client.patch(user_url, headers=hub.admin, json={"blocked": True})
        await expect(401)
        await client.patch(user_url, headers=hub.admin, json={"blocked": False})
        await expect(200)
        for change in (
            {**rule, "servers": [{"id": hub.servers["beta"], "level": "view"}]},
            {**rule, "role": "viewer"},
        ):
            resp = await client.put(rule_url, headers=hub.admin, json=change)
            assert resp.status_code == 200
            await expect(401)
        await client.put(rule_url, headers=hub.admin, json=rule)
        await expect(200)
        await client.delete(user_url, headers=hub.admin)
        await expect(401)
