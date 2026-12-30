"""E2E tests for the colors that tell groups apart."""

from __future__ import annotations

from httpx import AsyncClient

from hub.models.group import GroupColor

URL = "/api/v1/groups"


async def _create(client: AsyncClient, headers: dict[str, str], name: str, **data: str) -> str:
    resp = await client.post(URL, headers=headers, json={"name": name, **data})
    assert resp.status_code == 201, resp.text
    return str(resp.json()["data"]["color"])


async def test_new_groups_get_the_least_used_color(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    assert await _create(client, auth_headers, "chosen", color="orange") == "orange"
    given = [await _create(client, auth_headers, f"group-{i}") for i in range(len(GroupColor) - 1)]
    assert sorted([*given, "orange"]) == sorted(GroupColor)
    assert await _create(client, auth_headers, "one-more") == "blue"


async def test_changing_the_color_keeps_everything_else(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    await _create(client, auth_headers, "home", description="At home")
    resp = await client.patch(f"{URL}/home", headers=auth_headers, json={"color": "pink"})
    assert resp.status_code == 200
    group = (await client.get(f"{URL}/home", headers=auth_headers)).json()["data"]
    assert (group["color"], group["description"]) == ("pink", "At home")
    await client.patch(f"{URL}/home", headers=auth_headers, json={"description": "Moved"})
    group = (await client.get(f"{URL}/home", headers=auth_headers)).json()["data"]
    assert group["color"] == "pink"


async def test_only_predefined_colors_are_accepted(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    bad = {"name": "home", "color": "#ff0000"}
    assert (await client.post(URL, headers=auth_headers, json=bad)).status_code == 422
    await _create(client, auth_headers, "home")
    resp = await client.patch(f"{URL}/home", headers=auth_headers, json={"color": "#ff0000"})
    assert resp.status_code == 422
