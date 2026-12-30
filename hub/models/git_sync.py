"""Hub-wide settings for updating MCP servers from Git."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, SecretStr, computed_field
from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from hub.database import Base
from hub.models.base import TimestampMixin


def _repositories_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if value and not re.fullmatch(r"https?://[^\s/?#@]+(/\w[\w.-]*)+", value):
        raise ValueError("Use an address like https://git.example.com/owner")
    return value


class GitSyncSettings(Base, TimestampMixin):
    """The single row of update settings edited in the admin UI."""

    __tablename__ = "git_sync_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    enabled_for_new_servers: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Take a server's repository address from the .git folder in uploaded files
    detect_repository: Mapped[bool] = mapped_column(Boolean, nullable=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Forgejo address including the owner, e.g. https://git.example.com/owner
    repositories_url: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[str] = mapped_column(String(255), nullable=False)
    token: Mapped[str | None] = mapped_column(Text, nullable=True)  # encrypted


async def load_git_sync_settings(db: AsyncSession) -> GitSyncSettings:
    settings = await db.get(GitSyncSettings, 1)
    if settings is None:
        settings = GitSyncSettings(
            id=1,
            enabled=True,
            enabled_for_new_servers=False,
            detect_repository=True,
            interval_minutes=5,
            repositories_url="",
            branch="main",
        )
        db.add(settings)
        await db.flush()
    return settings


class GitSyncUpdate(BaseModel):
    enabled: bool | None = None
    enabled_for_new_servers: bool | None = None
    detect_repository: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    repositories_url: Annotated[str, AfterValidator(_repositories_url)] | None = None
    branch: str | None = Field(default=None, pattern=r"^\w[\w.-]*(/\w[\w.-]*)*$", max_length=255)
    token: SecretStr | None = None  # only sent to replace the stored one


class GitSyncRead(BaseModel):
    model_config = {"from_attributes": True}

    enabled: bool
    enabled_for_new_servers: bool
    detect_repository: bool
    interval_minutes: int
    repositories_url: str
    branch: str
    token: str | None = Field(exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def token_set(self) -> bool:
        return bool(self.token)
