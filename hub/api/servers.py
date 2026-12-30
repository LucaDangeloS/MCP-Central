"""MCP server CRUD + lifecycle action endpoints."""

from __future__ import annotations

import asyncio
import json
import shutil
from typing import Annotated, Any
from urllib.parse import urlsplit

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.git_sync import check_git_now
from hub.api.responses import ok, paginated
from hub.auth.access import Access
from hub.auth.admin import get_access, get_current_admin
from hub.config import get_settings
from hub.database import get_db
from hub.git_url import detect_git_url
from hub.models.git_sync import load_git_sync_settings
from hub.models.group import Group
from hub.models.server import (
    DEFAULT_TOKEN_HEADER,
    McpServer,
    ServerCreate,
    ServerRead,
    ServerStatus,
    ServerUpdate,
)
from hub.models.tool_call import ToolCallCount
from hub.process.health import get_process_manager
from hub.process.remote import encrypt_upstream_token

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/servers", tags=["servers"])

AdminDep = Annotated[str, Depends(get_current_admin)]
AccessDep = Annotated[Access, Depends(get_access)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


# What someone who may edit a server can change without being an admin. Everything else decides
# which code runs, holds secrets, or changes who has access.
_EDITOR_FIELDS = {
    "description",
    "disabled_tools",
    "auto_start",
    "restart_on_error",
    "rate_limit_rpm",
}


async def _get_server_or_404(db: AsyncSession, name: str) -> McpServer:
    result = await db.execute(
        select(McpServer).where(McpServer.name == name)
    )
    server = result.scalar_one_or_none()
    if server is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Server '{name}' not found",
        )
    return server


async def _get_server_for(
    db: AsyncSession, name: str, access: Access, *, edit: bool = False
) -> McpServer:
    server = await _get_server_or_404(db, name)
    if not access.can_view_server(server):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Server '{name}' not found"
        )
    if edit and not access.can_edit_server(server):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="You can only view this server"
        )
    return server


def _read_server(server: McpServer, access: Access) -> ServerRead:
    """Serialize a server, without secrets and hidden groups unless an admin asks."""
    data = ServerRead.model_validate(server)
    if access.is_admin:
        return data
    return data.model_copy(
        update={
            "can_edit": access.can_edit_server(server),
            "env_vars": dict.fromkeys(data.env_vars, "***"),
            "launch_args": [],
            "upstream_url": None,
            "group_ids": [gid for gid in data.group_ids if access.can_view_group(gid)],
        }
    )


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


def _update_upstream(server: McpServer, payload: ServerUpdate) -> None:
    changed = {name for name in payload.model_fields_set if name.startswith("upstream_")}
    if not changed:
        return
    if server.source_type != "proxy":
        raise HTTPException(status_code=422, detail="Upstream settings require a remote proxy")
    if payload.upstream_url is not None:
        url = str(payload.upstream_url)
        # Otherwise pointing the server at another host would reveal the saved token to that host.
        if (
            server.upstream_token
            and "upstream_token" not in changed
            and _origin(url) != _origin(server.upstream_url or "")
        ):
            raise HTTPException(
                status_code=422,
                detail="The new URL is on a different host. Enter the bearer token again, "
                "or remove it, so that the saved one is not sent there.",
            )
        server.upstream_url = url
    if payload.upstream_transport is not None:
        server.upstream_transport = payload.upstream_transport
    if payload.upstream_token_header is not None:
        server.upstream_token_header = payload.upstream_token_header
    if "upstream_token" in changed:
        server.upstream_token = (
            encrypt_upstream_token(payload.upstream_token.get_secret_value())
            if payload.upstream_token
            else None
        )


async def _load_groups(db: AsyncSession, group_ids: list[int]) -> list[Group]:
    """Resolve group IDs to Group rows, rejecting any that do not exist."""
    if not group_ids:
        return []
    unique_ids = list(dict.fromkeys(group_ids))
    result = await db.execute(select(Group).where(Group.id.in_(unique_ids)))
    groups = list(result.scalars().all())
    found_ids = {group.id for group in groups}
    missing = [gid for gid in unique_ids if gid not in found_ids]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Group(s) not found: {missing}",
        )
    return groups


async def _reload_server(db: AsyncSession, server_id: int) -> McpServer:
    """Re-fetch a server so its ``groups`` relationship is eagerly loaded."""
    result = await db.execute(select(McpServer).where(McpServer.id == server_id))
    return result.scalar_one()


@router.get("", summary="List the MCP servers you can see")
async def list_servers(
    access: AccessDep,
    db: DbDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    group_id: int | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
) -> dict[str, Any]:
    q = select(McpServer).where(access.visible_servers())
    if group_id is not None:
        q = q.where(McpServer.groups.any(Group.id == group_id))
    if status_filter is not None:
        q = q.where(McpServer.status == status_filter)

    total_result = await db.execute(select(func.count()).select_from(q.subquery()))
    total = total_result.scalar_one()

    q = q.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(q)
    servers = result.scalars().all()

    return paginated(
        [_read_server(s, access) for s in servers],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", status_code=status.HTTP_201_CREATED, summary="Register a new MCP server")
async def create_server(
    payload: ServerCreate,
    _admin: AdminDep,
    db: DbDep,
) -> dict[str, Any]:
    # Check for duplicate name
    existing = await db.execute(
        select(McpServer).where(McpServer.name == payload.name)
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Server named '{payload.name}' already exists",
        )

    remote = payload.remote
    git_sync = payload.git_sync
    if git_sync is None:
        git_sync = (await load_git_sync_settings(db)).enabled_for_new_servers
    server = McpServer(
        name=payload.name,
        description=payload.description,
        path=payload.name if remote else payload.path,
        entrypoint_module=payload.entrypoint_module,
        language=payload.language.value,
        launch_command=payload.launch_command,
        launch_args=json.dumps(payload.launch_args),
        env_vars=json.dumps(payload.env_vars),
        disabled_tools=json.dumps(payload.disabled_tools),
        manifest_tools=json.dumps(payload.manifest_tools),
        python_version_constraint=payload.python_version_constraint,
        source_type="proxy" if remote else payload.source_type,
        upstream_url=str(remote.url) if remote else None,
        upstream_transport=remote.transport if remote else None,
        upstream_token=(
            encrypt_upstream_token(remote.token.get_secret_value())
            if remote and remote.token
            else None
        ),
        upstream_token_header=remote.token_header if remote else DEFAULT_TOKEN_HEADER,
        rate_limit_rpm=remote.rate_limit_rpm if remote else 0,
        require_api_key=remote.require_api_key if remote else False,
        install_on_start=payload.install_on_start,
        git_sync=git_sync and remote is None,
        auto_start=payload.auto_start,
        restart_on_error=payload.restart_on_error and remote is None,
        status=ServerStatus.stopped.value,
    )
    if payload.group_ids:
        server.groups = await _load_groups(db, payload.group_ids)
    db.add(server)
    await db.flush()
    server = await _reload_server(db, server.id)
    logger.info("server_registered", server_name=server.name)
    return ok(ServerRead.model_validate(server))


@router.get("/{name}", summary="Get a single MCP server")
async def get_server(
    name: str,
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    server = await _get_server_for(db, name, access)
    return ok(_read_server(server, access))


@router.patch("/{name}", summary="Update MCP server metadata")
async def update_server(
    name: str,
    payload: ServerUpdate,
    access: AccessDep,
    db: DbDep,
    request: Request,
) -> dict[str, Any]:
    server = await _get_server_for(db, name, access, edit=True)
    if not access.is_admin and (forbidden := payload.model_fields_set - _EDITOR_FIELDS):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only admins can change: {', '.join(sorted(forbidden))}",
        )

    if payload.description is not None:
        server.description = payload.description
    if payload.entrypoint_module is not None:
        server.entrypoint_module = payload.entrypoint_module
    if payload.language is not None:
        server.language = payload.language.value
    if payload.launch_command is not None:
        server.launch_command = payload.launch_command
    if payload.launch_args is not None:
        server.launch_args = json.dumps(payload.launch_args)
    if payload.env_vars is not None:
        server.env_vars = json.dumps(payload.env_vars)
    if payload.disabled_tools is not None:
        server.disabled_tools = json.dumps(payload.disabled_tools)
    if payload.manifest_tools is not None:
        server.manifest_tools = json.dumps(payload.manifest_tools)
    if payload.install_on_start is not None:
        server.install_on_start = payload.install_on_start
    if payload.auto_start is not None:
        server.auto_start = payload.auto_start
    if payload.restart_on_error is not None:
        server.restart_on_error = payload.restart_on_error
    if payload.git_sync and server.source_type == "proxy":
        raise HTTPException(status_code=422, detail="Remote proxies have no code to update")
    if payload.git_sync is not None:
        server.git_sync = payload.git_sync
    if payload.git_url is not None and payload.git_url.strip() != (server.git_url or ""):
        server.git_url = payload.git_url.strip() or None
        server.git_commit = server.git_commit_message = server.git_latest_commit = None
        server.git_checked_at = server.git_error = None
    if payload.rate_limit_rpm is not None:
        server.rate_limit_rpm = payload.rate_limit_rpm
    if payload.require_api_key is not None:
        server.require_api_key = payload.require_api_key
    _update_upstream(server, payload)
    if payload.group_ids is not None:
        server.groups = await _load_groups(db, payload.group_ids)

    await db.flush()
    server = await _reload_server(db, server.id)
    logger.info("server_updated", server_name=server.name, by=access.username)
    if payload.git_sync:
        await db.commit()
        check_git_now(request)
    return ok(_read_server(server, access))


@router.get("/{name}/detected-repository", summary="Find the repository in the deployed files")
async def detect_server_repository(name: str, _admin: AdminDep, db: DbDep) -> dict[str, Any]:
    server = await _get_server_or_404(db, name)
    server_dir = get_settings().servers_dir / server.path
    return ok({"git_url": await asyncio.to_thread(detect_git_url, server_dir)})


@router.get("/{name}/tools", summary="List tools exposed by a running MCP server")
async def list_server_tools(
    name: str,
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    """Return the raw tool list from the MCP server's in-memory registry.

    Works only while the server is running; returns an empty list otherwise.
    """
    await _get_server_for(db, name, access)
    pm = get_process_manager()
    if not hasattr(pm, "_mcp_router"):
        return ok([])
    mcp_router = pm._mcp_router
    # Return un-namespaced tools so the UI sees original names + descriptions
    tools: list[dict[str, Any]] = [dict(tool) for tool in mcp_router._tool_registry.get(name, [])]
    counts_result = await db.execute(
        select(ToolCallCount).where(ToolCallCount.server_name == name)
    )
    counts = {row.tool_name: row.call_count for row in counts_result.scalars().all()}
    for tool in tools:
        tool["call_count"] = counts.get(str(tool.get("name", "")), 0)
    return ok(tools)


@router.delete("/{name}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an MCP server")
async def delete_server(
    name: str,
    _admin: AdminDep,
    db: DbDep,
) -> None:
    server = await _get_server_or_404(db, name)
    settings = get_settings()
    servers_root = settings.servers_dir.resolve()
    server_dir = (servers_root / server.path).resolve()
    try:
        server_dir.relative_to(servers_root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Refusing to delete server directory outside servers root: {server.path}",
        ) from exc
    try:
        pm = get_process_manager()
        await pm.stop_server(name)
    except RuntimeError:
        logger.warning("delete_server_process_manager_unavailable", server_name=name)
    except Exception as exc:
        import traceback

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": f"Failed to stop server '{name}' before deletion: {exc}",
                "traceback": traceback.format_exc(),
            },
        ) from exc
    try:
        if server.source_type != "proxy" and await asyncio.to_thread(server_dir.exists):
            await asyncio.to_thread(shutil.rmtree, server_dir)
    except Exception as exc:
        import traceback

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": f"Failed to delete server files for '{name}': {exc}",
                "traceback": traceback.format_exc(),
            },
        ) from exc
    await db.delete(server)
    logger.info("server_deleted", server_name=server.name, server_dir=str(server_dir))


# ------------------------------------------------------------------ #
# Lifecycle action endpoints                                           #
# ------------------------------------------------------------------ #


@router.post("/{name}/start", summary="Start an MCP server process")
async def start_server(
    name: str,
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    await _get_server_for(db, name, access, edit=True)
    pm = get_process_manager()
    try:
        await pm.start_server(name)
    except Exception as exc:
        import traceback
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": f"Failed to start server '{name}': {exc}",
                "traceback": traceback.format_exc(),
            },
        ) from exc
    server = await _get_server_for(db, name, access, edit=True)
    return ok(_read_server(server, access))


@router.post("/{name}/stop", summary="Stop an MCP server process")
async def stop_server(
    name: str,
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    await _get_server_for(db, name, access, edit=True)
    pm = get_process_manager()
    await pm.stop_server(name)
    server = await _get_server_for(db, name, access, edit=True)
    return ok(_read_server(server, access))


@router.post("/{name}/restart", summary="Restart an MCP server process")
async def restart_server(
    name: str,
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    await _get_server_for(db, name, access, edit=True)
    pm = get_process_manager()
    try:
        await pm.restart_server(name)
    except Exception as exc:
        import traceback
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": f"Failed to restart server '{name}': {exc}",
                "traceback": traceback.format_exc(),
            },
        ) from exc
    server = await _get_server_for(db, name, access, edit=True)
    return ok(_read_server(server, access))
