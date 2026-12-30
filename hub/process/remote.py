"""Connect registered remote MCP servers through the Python SDK."""

from __future__ import annotations

import asyncio
import hashlib
import json
import traceback
from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from cryptography.fernet import Fernet
from httpx import AsyncClient, Auth, Timeout
from mcp import ClientSession, types
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from hub.config import get_settings
from hub.models.server import DEFAULT_TOKEN_HEADER, McpServer


def _token_cipher() -> Fernet:
    key = f"mcp-central upstream token:{get_settings().secret_key}".encode()
    return Fernet(urlsafe_b64encode(hashlib.sha256(key).digest()))


def encrypt_upstream_token(token: str) -> str:
    return _token_cipher().encrypt(token.encode()).decode()


def decrypt_upstream_token(token: str) -> str:
    return _token_cipher().decrypt(token.encode()).decode()


def _make_sse_client(
    headers: dict[str, str] | None = None,
    timeout: Timeout | None = None,
    auth: Auth | None = None,
) -> AsyncClient:
    return AsyncClient(headers=headers, timeout=timeout, auth=auth)


class RemoteServer:
    """Open an isolated upstream session for discovery or one forwarded request."""

    def __init__(self, server: McpServer) -> None:
        if not server.upstream_url or server.upstream_transport not in ("sse", "streamable-http"):
            raise ValueError("Missing remote MCP URL or transport")
        self.url = server.upstream_url
        self.transport = server.upstream_transport
        self.token = (
            decrypt_upstream_token(server.upstream_token)
            if server.upstream_token
            else ""
        )
        self.token_header = server.upstream_token_header or DEFAULT_TOKEN_HEADER

    def redact(self, value: str) -> str:
        return value.replace(self.token, "[REDACTED]") if self.token else value

    def _redact_values(self, value: Any) -> Any:
        # SDK result payloads can contain arbitrary nested JSON.
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, list):
            return [self._redact_values(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact_values(item) for key, item in value.items()}
        return value

    def _headers(self) -> dict[str, str]:
        if not self.token:
            return {}
        is_default = self.token_header.lower() == DEFAULT_TOKEN_HEADER.lower()
        return {self.token_header: f"Bearer {self.token}" if is_default else self.token}

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[ClientSession]:
        headers = self._headers()
        try:
            timeout = get_settings().server_request_timeout_seconds
            async with asyncio.timeout(timeout), AsyncExitStack() as stack:
                if self.transport == "sse":
                    read, write = await stack.enter_async_context(
                        sse_client(self.url, headers=headers, httpx_client_factory=_make_sse_client)
                    )
                else:
                    http = await stack.enter_async_context(
                        AsyncClient(headers=headers, timeout=Timeout(timeout))
                    )
                    read, write, _ = await stack.enter_async_context(
                        streamable_http_client(self.url, http_client=http)
                    )
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                yield session
        except Exception:
            details = self.redact(traceback.format_exc())
            raise RuntimeError(f"Upstream {self.transport} connection failed:\n{details}") from None

    async def discover_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        async with self._session() as session:
            while True:
                page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
                tools.extend(
                    tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for tool in page.tools
                )
                cursor = page.nextCursor
                if cursor is None:
                    return tools
                if cursor in seen_cursors:
                    raise ValueError("Upstream repeated a tools/list pagination cursor")
                seen_cursors.add(cursor)

    async def call(self, message: str) -> str:
        request = json.loads(message)
        response = {"jsonrpc": "2.0", "id": request["id"]}
        async with self._session() as session:
            try:
                result = await session.send_request(
                    types.ClientRequest(
                        types.CallToolRequest(
                            params=types.CallToolRequestParams(**request["params"])
                        )
                    ),
                    types.CallToolResult,
                )
                response["result"] = result.model_dump(
                    mode="json", by_alias=True, exclude_none=True
                )
            except McpError as exc:
                response["error"] = exc.error.model_dump(mode="json", exclude_none=True)
        return json.dumps(self._redact_values(response), ensure_ascii=False)
