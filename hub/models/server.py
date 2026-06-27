"""McpServer ORM model + Pydantic schemas."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hub.database import Base
from hub.models.associations import server_groups
from hub.models.base import TimestampMixin

_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$"


class ServerStatus(enum.StrEnum):
    stopped = "stopped"
    starting = "starting"
    running = "running"
    error = "error"
    restarting = "restarting"


class ServerLanguage(enum.StrEnum):
    python = "python"
    javascript = "javascript"
    typescript = "typescript"


class McpServer(Base, TimestampMixin):
    """A registered MCP server managed by this hub."""

    __tablename__ = "mcp_servers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Filesystem path relative to servers_dir
    path: Mapped[str] = mapped_column(String(256), nullable=False)
    # Python module entrypoint, e.g. "main" or "mypackage.server"
    entrypoint_module: Mapped[str] = mapped_column(String(256), nullable=False, default="main")
    # Runtime language detected from the package manifest / files.
    language: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ServerLanguage.python.value
    )
    # Optional explicit argv command and JSON-encoded args for JS/TS/npm/npx launchers.
    launch_command: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    launch_args: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    # JSON-encoded env vars to inject (non-secret metadata only; secrets come from .env)
    env_vars: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # JSON-encoded list of tool names (un-namespaced) that are disabled for this server
    disabled_tools: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    # JSON-encoded tool declarations from manifest.json, used as fallback discovery metadata
    manifest_tools: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    # Python version constraint string, e.g. ">=3.10"
    python_version_constraint: Mapped[str] = mapped_column(
        String(32), nullable=False, default=""
    )
    # Deployment kind: package, single_file, or codebase
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="package")
    # Codebase-backed servers refresh dependencies on every start.
    install_on_start: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Lifecycle
    auto_start: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    restart_on_error: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ServerStatus.stopped.value
    )
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    restart_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Last error traceback (full, never truncated)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    last_error_at: Mapped[datetime | None] = mapped_column(nullable=True, default=None)

    # Group membership (many-to-many — a server can belong to multiple groups)
    groups: Mapped[list[Group]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Group", secondary=server_groups, back_populates="servers", lazy="selectin"
    )
    api_keys: Mapped[list[ApiKey]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "ApiKey", back_populates="server", lazy="selectin"
    )

    @property
    def group_ids(self) -> list[int]:
        """IDs of the groups this server belongs to (for serialization)."""
        return [group.id for group in self.groups]


# ------------------------------------------------------------------ #
# Pydantic schemas                                                     #
# ------------------------------------------------------------------ #


class ServerCreate(BaseModel):
    name: str = Field(..., pattern=_NAME_PATTERN)
    description: str = Field(default="", max_length=500)
    path: str
    entrypoint_module: str = "main"
    language: ServerLanguage = ServerLanguage.python
    launch_command: str = ""
    launch_args: list[str] = Field(default_factory=list)
    env_vars: dict[str, str] = Field(default_factory=dict)
    disabled_tools: list[str] = Field(default_factory=list)
    manifest_tools: list[dict[str, Any]] = Field(default_factory=list)
    python_version_constraint: str = ""
    source_type: str = "package"
    install_on_start: bool = False
    auto_start: bool = True
    restart_on_error: bool = True
    group_ids: list[int] = Field(default_factory=list)


class ServerUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    entrypoint_module: str | None = None
    language: ServerLanguage | None = None
    launch_command: str | None = None
    launch_args: list[str] | None = None
    env_vars: dict[str, str] | None = None
    disabled_tools: list[str] | None = None
    manifest_tools: list[dict[str, Any]] | None = None
    install_on_start: bool | None = None
    auto_start: bool | None = None
    restart_on_error: bool | None = None
    group_ids: list[int] | None = None


class ServerRead(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    description: str
    path: str
    entrypoint_module: str
    language: str
    launch_command: str
    launch_args: list[str]
    env_vars: dict[str, Any]
    disabled_tools: list[str]
    manifest_tools: list[dict[str, Any]]
    python_version_constraint: str
    source_type: str
    install_on_start: bool
    auto_start: bool
    restart_on_error: bool
    status: str
    pid: int | None
    restart_count: int
    last_error: str | None
    last_error_at: datetime | None
    group_ids: list[int]
    created_at: datetime
    updated_at: datetime

    @field_validator("env_vars", mode="before")
    @classmethod
    def parse_env_vars(cls, v: object) -> dict[str, Any]:
        import json

        if isinstance(v, str):
            return json.loads(v)  # type: ignore[no-any-return]
        return v  # type: ignore[return-value]

    @field_validator("launch_args", mode="before")
    @classmethod
    def parse_launch_args(cls, v: object) -> list[str]:
        import json

        if isinstance(v, str):
            return json.loads(v)  # type: ignore[no-any-return]
        return v  # type: ignore[return-value]

    @field_validator("disabled_tools", mode="before")
    @classmethod
    def parse_disabled_tools(cls, v: object) -> list[str]:
        import json

        if isinstance(v, str):
            return json.loads(v)  # type: ignore[no-any-return]
        return v  # type: ignore[return-value]

    @field_validator("manifest_tools", mode="before")
    @classmethod
    def parse_manifest_tools(cls, v: object) -> list[dict[str, Any]]:
        import json

        if isinstance(v, str):
            return json.loads(v)  # type: ignore[no-any-return]
        return v  # type: ignore[return-value]
