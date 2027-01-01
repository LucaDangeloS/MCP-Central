"""API key authentication for MCP group endpoints."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from hub.auth.sso import access_for_user, load_sso_config
from hub.database import get_db
from hub.models.api_key import ApiKey
from hub.models.group import Group
from hub.models.server import McpServer
from hub.models.sso import Role

logger = structlog.get_logger(__name__)

_KEY_LENGTH = 32  # bytes → 64 hex chars

_header_scheme = APIKeyHeader(name="Authorization", auto_error=False)


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext_key, key_hash, key_prefix).

    The plaintext is shown once to the user and never persisted.
    Only key_hash (SHA-256) and key_prefix are stored.
    """
    plaintext = secrets.token_hex(_KEY_LENGTH)
    key_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    key_prefix = plaintext[:8]
    return plaintext, key_hash, key_prefix


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


async def record_key_use(db: AsyncSession, key: ApiKey | None) -> None:
    if key is None:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    await db.execute(
        update(ApiKey)
        .where(ApiKey.id == key.id, or_(ApiKey.last_used_at.is_(None), ApiKey.last_used_at < now))
        .values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )


async def group_requires_key(db: AsyncSession, group: Group) -> bool:
    """A group endpoint is public until it is protected or has a key assigned."""
    if group.require_api_key:
        return True
    keys = select(func.count()).select_from(ApiKey).where(ApiKey.group_id == group.id)
    return (await db.scalar(keys) or 0) > 0


async def server_requires_key(db: AsyncSession, server: McpServer) -> bool:
    if server.require_api_key:
        return True
    keys = select(func.count()).select_from(ApiKey).where(ApiKey.server_id == server.id)
    if await db.scalar(keys):
        return True
    for group in server.groups:
        if await group_requires_key(db, group):
            return True
    return False


async def owner_keeps_access(db: AsyncSession, key: ApiKey) -> bool:
    """A personal key works only while its owner could still create it."""
    if key.owner is None:
        return True
    access = await access_for_user(db, key.owner, await load_sso_config(db))
    if access is None or access.role is Role.viewer:
        return False
    if key.group_id is not None:
        return access.can_view_group(key.group_id)
    server = await db.get(McpServer, key.server_id) if key.server_id is not None else None
    return server is not None and access.can_view_server(server)


async def servers_open_to_key(
    db: AsyncSession, key: ApiKey, servers: Iterable[McpServer]
) -> list[McpServer]:
    """Servers the key reaches. A group key skips those its owner may not see."""
    in_scope = [
        server
        for server in servers
        if key.server_id == server.id
        or (key.group_id is not None and key.group_id in server.group_ids)
    ]
    if key.owner is None:
        return in_scope
    access = await access_for_user(db, key.owner, await load_sso_config(db))
    if access is None:
        return []
    return [server for server in in_scope if access.can_view_server(server)]


async def delete_personal_key(db: AsyncSession, key: ApiKey) -> None:
    """Delete a key without opening its endpoint, which is public once no key is left."""
    if key.group_id is not None:
        group = await db.get(Group, key.group_id)
        if group is not None:
            group.require_api_key = True
    if key.server_id is not None:
        server = await db.get(McpServer, key.server_id)
        if server is not None:
            server.require_api_key = True
    await db.delete(key)


async def verify_api_key(
    header_value: Annotated[str | None, Security(_header_scheme)] = None,
    db: AsyncSession = Depends(get_db),
) -> ApiKey:
    """Resolve and validate an API key from the request.

    Accepts:
    - ``Authorization: Bearer <key>`` header
    """
    raw: str | None = None

    if header_value:
        if header_value.lower().startswith("bearer "):
            raw = header_value[7:].strip()
        else:
            raw = header_value.strip()

    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key required",
        )

    key_hash = hash_key(raw)

    result = await db.execute(
        select(ApiKey).where(ApiKey.key_hash == key_hash)
    )
    api_key = result.scalar_one_or_none()

    if api_key is None or not await owner_keeps_access(db, api_key):
        logger.warning("invalid_api_key_attempt", key_prefix=raw[:8])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
        )

    return api_key


class ApiKeyAuth:
    """Callable dependency that checks an API key belongs to a specific group."""

    def __init__(self, group_name: str) -> None:
        self.group_name = group_name

    async def __call__(
        self,
        api_key: Annotated[ApiKey, Depends(verify_api_key)],
    ) -> ApiKey:
        if api_key.group is None or api_key.group.name != self.group_name:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"API key is not authorised for group '{self.group_name}'",
            )
        return api_key
