"""E2E tests for Git update settings."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from httpx import AsyncClient

Headers = dict[str, str]


async def add_server(client: AsyncClient, headers: Headers, **values: object) -> dict[str, object]:
    resp = await client.post(
        "/api/v1/servers", headers=headers, json={"name": "demo-mcp", "path": "demo-mcp", **values}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


async def test_requires_auth(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/git-sync")).status_code == 401
    assert (await client.patch("/api/v1/git-sync", json={})).status_code == 401


async def test_saves_settings_without_returning_the_token(
    client: AsyncClient, auth_headers: Headers
) -> None:
    changes = {
        "enabled": False,
        "interval_minutes": 30,
        "repositories_url": "https://git.test/me/",
        "token": "secret-token",
    }
    resp = await client.patch("/api/v1/git-sync", headers=auth_headers, json=changes)
    assert resp.status_code == 200
    resp = await client.patch("/api/v1/git-sync", headers=auth_headers, json={"branch": "dev"})
    assert "secret-token" not in resp.text
    assert (await client.get("/api/v1/git-sync", headers=auth_headers)).json()["data"] == {
        "enabled": False,
        "enabled_for_new_servers": False,
        "detect_repository": True,
        "interval_minutes": 30,
        "repositories_url": "https://git.test/me",
        "branch": "dev",
        "token_set": True,
    }


@pytest.mark.parametrize(
    "change", [{"interval_minutes": 0}, {"repositories_url": "git.test"}, {"branch": "../x"}]
)
async def test_rejects_invalid_settings(
    client: AsyncClient, auth_headers: Headers, change: dict[str, object]
) -> None:
    resp = await client.patch("/api/v1/git-sync", headers=auth_headers, json=change)
    assert resp.status_code == 422


async def test_new_servers_follow_the_default(client: AsyncClient, auth_headers: Headers) -> None:
    assert (await add_server(client, auth_headers))["git_sync"] is False
    await client.patch(
        "/api/v1/git-sync", headers=auth_headers, json={"enabled_for_new_servers": True}
    )
    assert (await add_server(client, auth_headers, name="second-mcp"))["git_sync"] is True
    third = await add_server(client, auth_headers, name="third-mcp", git_sync=False)
    assert third["git_sync"] is False


async def test_changes_a_servers_switch_and_repository(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await add_server(client, auth_headers)
    url = "/api/v1/servers/demo-mcp"
    resp = await client.patch(
        url, headers=auth_headers, json={"git_sync": True, "git_url": "git@git.test:me/tool.git"}
    )
    assert resp.json()["data"]["git_sync"] is True
    assert resp.json()["data"]["git_url"] == "https://git.test/me/tool"
    resp = await client.patch(url, headers=auth_headers, json={"git_url": ""})
    assert resp.json()["data"]["git_url"] is None
    resp = await client.patch(url, headers=auth_headers, json={"git_url": "nonsense"})
    assert resp.status_code == 422


async def test_proxies_cannot_be_updated(client: AsyncClient, auth_headers: Headers) -> None:
    remote = {"url": "https://mcp.test/mcp"}
    server = await add_server(client, auth_headers, path="", remote=remote, git_sync=True)
    assert server["git_sync"] is False
    resp = await client.patch(
        "/api/v1/servers/demo-mcp", headers=auth_headers, json={"git_sync": True}
    )
    assert resp.status_code == 422


async def test_detects_the_repository_of_an_upload(
    client: AsyncClient, auth_headers: Headers
) -> None:
    buffer = io.BytesIO()
    manifest = {"name": "git-upload", "version": "1", "description": "", "entrypoint": "main.py"}
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("requirements.txt", "")
        archive.writestr("main.py", "")
        archive.writestr(".git/config", '[remote "origin"]\n\turl = https://git.test/me/up.git\n')
    try:
        resp = await client.post(
            "/api/v1/upload",
            headers=auth_headers,
            files={"file": ("up.zip", buffer.getvalue(), "application/zip")},
        )
        assert resp.status_code in (200, 201), resp.text
        assert resp.json()["data"]["server"]["git_url"] == "https://git.test/me/up"
        resp = await client.get(
            "/api/v1/servers/git-upload/detected-repository", headers=auth_headers
        )
        assert resp.json()["data"] == {"git_url": "https://git.test/me/up"}
    finally:
        await client.delete("/api/v1/servers/git-upload", headers=auth_headers)
    assert not Path(os.environ["SERVERS_DIR"], "git-upload").exists()
