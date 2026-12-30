"""Exercise remote registration and the actual SDK transport through the hub."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hub.models.server import McpServer
from hub.process.manager import ProcessManager


async def test_remote_streamable_http(
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert db_session.bind is not None
    manager = ProcessManager(async_sessionmaker(db_session.bind, expire_on_commit=False))
    monkeypatch.setattr("hub.main._process_manager", manager)
    monkeypatch.setattr("hub.mcp.proxy.monotonic", lambda: 60.0)
    upstream_token = "upstream-test-token"
    tool_calls: list[dict[str, Any]] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {upstream_token}"
        assert request.url == "https://upstream.example/mcp"
        body = json.loads(request.content)
        match body["method"]:
            case "initialize":
                result = {
                    "protocolVersion": body["params"]["protocolVersion"],
                    "serverInfo": {"name": "test-upstream", "version": "1"},
                    "capabilities": {"tools": {}},
                }
            case "notifications/initialized":
                return httpx.Response(202)
            case "tools/list":
                if "cursor" in body.get("params", {}):
                    result = {"tools": [{"name": "extra", "inputSchema": {"type": "object"}}]}
                else:
                    result = {
                        "tools": [{"name": "echo", "inputSchema": {"type": "object"}}],
                        "nextCursor": "page-2",
                    }
            case "tools/call":
                tool_calls.append(body["params"])
                result = {"content": [{"type": "text", "text": f"echo {upstream_token}"}]}
            case other:
                pytest.fail(f"Unexpected upstream method: {other}")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    def upstream_client(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(upstream), **kwargs)

    monkeypatch.setattr("hub.process.remote.AsyncClient", upstream_client)
    create = await client.post(
        "/api/v1/servers",
        headers=auth_headers,
        json={
            "name": "remote-server",
            "remote": {
                "url": "https://upstream.example/mcp",
                "token": upstream_token,
                "rate_limit_rpm": 1,
            },
        },
    )
    assert create.status_code == 201, create.text
    server_id = create.json()["data"]["id"]
    assert upstream_token not in create.text
    assert await db_session.scalar(select(McpServer.upstream_token))
    assert await db_session.scalar(select(McpServer.upstream_token)) != upstream_token

    start = await client.post("/api/v1/servers/remote-server/start", headers=auth_headers)
    assert start.status_code == 200, start.text
    tools = await client.get("/api/v1/servers/remote-server/tools", headers=auth_headers)
    assert [tool["name"] for tool in tools.json()["data"]] == ["echo", "extra"]

    key = await client.post(
        "/api/v1/keys", headers=auth_headers, json={"label": "test", "server_id": server_id}
    )
    key_data = key.json()["data"]
    assert key_data["last_used_at"] is None
    key_headers = {"Authorization": f"Bearer {key_data['plaintext_key']}"}
    body = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {"name": "remote-server__echo", "arguments": {"message": "hello"}},
    }
    endpoint = "/mcp/server/remote-server"
    assert (await client.post(endpoint, json=body)).status_code == 401
    keys = await client.get("/api/v1/keys", headers=auth_headers)
    assert keys.json()["data"][0]["last_used_at"] is None
    call = await client.post(endpoint, json=body, headers=key_headers)
    assert call.json()["id"] == 42
    assert call.json()["result"]["content"][0]["text"] == "echo [REDACTED]"
    limited = await client.post("/mcp", json=body, headers=key_headers)
    assert limited.json()["error"]["code"] == -32029
    assert tool_calls == [{"name": "echo", "arguments": {"message": "hello"}}]

    logs = await client.get("/api/v1/logs?server_name=remote-server", headers=auth_headers)
    assert len(logs.json()["data"]) == 1
    entry = logs.json()["data"][0]
    assert entry["raw"].startswith("Tool echo finished with success in ")
    assert "echo [REDACTED]" not in json.dumps(entry)
    keys = await client.get("/api/v1/keys", headers=auth_headers)
    assert keys.json()["data"][0]["last_used_at"].endswith("Z")

    revoke = await client.delete(f"/api/v1/keys/{key_data['id']}", headers=auth_headers)
    assert revoke.status_code == 204
    assert (await client.post(endpoint, json=body, headers=key_headers)).status_code == 401
    assert (await client.post(endpoint, json=body)).status_code == 401

    stop = await client.post("/api/v1/servers/remote-server/stop", headers=auth_headers)
    assert stop.json()["data"]["status"] == "stopped"
    assert manager.list_running() == []


async def test_remote_rejects_unsupported_url(
    client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/servers",
        headers=auth_headers,
        json={"name": "remote-server", "remote": {"url": "file:///etc/passwd"}},
    )
    assert response.status_code == 422
