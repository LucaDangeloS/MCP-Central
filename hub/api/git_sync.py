"""Settings for updating MCP servers from Git."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.responses import ok
from hub.auth.admin import get_current_admin
from hub.database import get_db
from hub.models.git_sync import GitSyncRead, GitSyncUpdate, load_git_sync_settings
from hub.process.remote import encrypt_upstream_token

router = APIRouter(prefix="/git-sync", tags=["git-sync"])

AdminDep = Annotated[str, Depends(get_current_admin)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


def check_git_now(request: Request) -> None:
    """Let the updater pick up changed settings instead of waiting for its next check."""
    git_sync = getattr(request.app.state, "git_sync", None)
    if git_sync is not None:
        git_sync.wake()


@router.get("", summary="Get Git update settings")
async def get_git_sync(_admin: AdminDep, db: DbDep) -> dict[str, Any]:
    return ok(GitSyncRead.model_validate(await load_git_sync_settings(db)))


@router.patch("", summary="Change Git update settings")
async def update_git_sync(
    payload: GitSyncUpdate, _admin: AdminDep, db: DbDep, request: Request
) -> dict[str, Any]:
    settings = await load_git_sync_settings(db)
    for field, value in payload.model_dump(exclude_none=True, exclude={"token"}).items():
        setattr(settings, field, value)
    if payload.token and payload.token.get_secret_value().strip():
        settings.token = encrypt_upstream_token(payload.token.get_secret_value().strip())
    await db.commit()
    check_git_now(request)
    return ok(GitSyncRead.model_validate(settings))
