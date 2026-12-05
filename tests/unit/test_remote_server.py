"""Exercise the legacy SSE transport through the MCP SDK."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from hub.models.server import McpServer
from hub.process.remote import RemoteServer


class EventStream(httpx.AsyncByteStream):
    def __init__(self, messages: asyncio.Queue[bytes]) -> None:
        self.messages = messages

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"event: endpoint\ndata: /messages?session=1\n\n"
        while True:
            yield await self.messages.get()


async def test_legacy_sse_discovery_and_error(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: asyncio.Queue[bytes] = asyncio.Queue()

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/sse"
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=EventStream(messages)
            )
        assert request.url.path == "/messages"
        body = json.loads(request.content)
        match body["method"]:
            case "initialize":
                reply = {
                    "result": {
                        "protocolVersion": body["params"]["protocolVersion"],
                        "serverInfo": {"name": "test-sse", "version": "1"},
                        "capabilities": {"tools": {}},
                    }
                }
            case "notifications/initialized":
                return httpx.Response(202)
            case "tools/list":
                reply = {"result": {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}}
            case "tools/call":
                reply = {"error": {"code": -32602, "message": "Rejected by upstream"}}
            case other:
                pytest.fail(f"Unexpected upstream method: {other}")
        response = json.dumps({"jsonrpc": "2.0", "id": body["id"], **reply})
        messages.put_nowait(f"event: message\ndata: {response}\n\n".encode())
        return httpx.Response(202)

    def upstream_client(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(upstream), **kwargs)

    monkeypatch.setattr("hub.process.remote.AsyncClient", upstream_client)
    remote = RemoteServer(
        McpServer(upstream_url="https://upstream.example/sse", upstream_transport="sse")
    )
    assert [tool["name"] for tool in await remote.discover_tools()] == ["echo"]
    reply = await remote.call(json.dumps({"id": 123, "params": {"name": "echo"}}))
    assert json.loads(reply) == {
        "jsonrpc": "2.0",
        "id": 123,
        "error": {"code": -32602, "message": "Rejected by upstream"},
    }
