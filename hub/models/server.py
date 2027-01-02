"""McpServer ORM model + Pydantic schemas."""

from __future__ import annotations

import enum
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    HttpUrl,
    SecretStr,
    field_validator,
    model_validator,
)
from sqlalchemy import Boolean, DateTime, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hub.database import Base
from hub.git_url import normalize_git_url
from hub.models.associations import server_groups
from hub.models.base import TimestampMixin

_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$"


DEFAULT_TOKEN_HEADER = "Authorization"
# Headers that the MCP and HTTP clients set themselves
_RESERVED_HEADERS = {
    "accept",
    "accept-encoding",
    "connection",
    "content-length",
    "content-type",
    "host",
    "last-event-id",
    "mcp-protocol-version",
    "mcp-session-id",
    "transfer-encoding",
    "user-agent",
}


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
    upstream_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    upstream_transport: Mapped[str | None] = mapped_column(String(32), nullable=True)
    upstream_token: Mapped[str | None] = mapped_column(Text, nullable=True)  # encrypted
    # Authorization sends "Bearer <token>"; any other header sends the token alone
    upstream_token_header: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default=DEFAULT_TOKEN_HEADER,
        server_default=DEFAULT_TOKEN_HEADER,
    )
    rate_limit_rpm: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    require_api_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Codebase-backed servers refresh dependencies on every start.
    install_on_start: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Updates from Git
    git_sync: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Repository address; empty means the one named after the server in the hub-wide address
    git_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)  # installed version
    git_commit_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_latest_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    git_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    git_error: Mapped[str | None] = mapped_column(Text, nullable=True)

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

    @property
    def api_key_count(self) -> int:
        """Keys for this server itself, not for its groups."""
        return len(self.api_keys)

    @property
    def api_key_required(self) -> bool:
        """Whether it needs a key: by its own setting, while it has any key, or by a group."""
        return (
            self.require_api_key
            or self.api_key_count > 0
            or any(group.api_key_required for group in self.groups)
        )

    @property
    def upstream_token_set(self) -> bool:
        """Whether a token is saved. The token itself never leaves the hub's API."""
        return bool(self.upstream_token)


# ------------------------------------------------------------------ #
# Pydantic schemas                                                     #
# ------------------------------------------------------------------ #


def _validate_upstream_url(url: HttpUrl) -> HttpUrl:
    if url.username is not None or url.password is not None or url.fragment is not None:
        raise ValueError("Use a URL without credentials or a fragment")
    return url


def _validate_upstream_token(token: SecretStr) -> SecretStr:
    if any(not 33 <= ord(char) <= 126 for char in token.get_secret_value()):
        raise ValueError("Bearer token must contain only visible ASCII characters")
    return token


def _validate_token_header(name: str) -> str:
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,128}", name):
        raise ValueError("Use a header name such as Authorization or X-API-Key")
    if name.lower() in _RESERVED_HEADERS:
        raise ValueError(f"{name} is set by the MCP connection itself; use another header")
    return name


UpstreamUrl = Annotated[HttpUrl, AfterValidator(_validate_upstream_url)]
UpstreamTransport = Literal["streamable-http", "sse"]
UpstreamToken = Annotated[SecretStr, AfterValidator(_validate_upstream_token)]
TokenHeader = Annotated[str, AfterValidator(_validate_token_header)]


class RemoteServerConfig(BaseModel):
    url: UpstreamUrl
    transport: UpstreamTransport = "streamable-http"
    token: UpstreamToken | None = None
    token_header: TokenHeader = DEFAULT_TOKEN_HEADER
    rate_limit_rpm: int = Field(default=0, ge=0, le=100_000)
    require_api_key: bool = True


class ServerCreate(BaseModel):
    name: str = Field(..., pattern=_NAME_PATTERN)
    description: str = Field(default="", max_length=500)
    path: str = ""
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
    git_sync: bool | None = None  # None uses the hub-wide default
    remote: RemoteServerConfig | None = None

    @model_validator(mode="after")
    def validate_source(self) -> ServerCreate:
        if self.remote is None and (self.source_type == "proxy" or not self.path):
            raise ValueError("A server requires either a local path or a remote configuration")
        return self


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
    git_sync: bool | None = None
    git_url: str | None = None  # "" goes back to the hub-wide address
    rate_limit_rpm: int | None = Field(default=None, ge=0, le=100_000)
    upstream_url: UpstreamUrl | None = None
    upstream_transport: UpstreamTransport | None = None
    upstream_token: UpstreamToken | None = None  # null removes the saved token
    upstream_token_header: TokenHeader | None = None
    require_api_key: bool | None = None

    @field_validator("git_url")
    @classmethod
    def validate_git_url(cls, value: str | None) -> str | None:
        return normalize_git_url(value) if value and value.strip() else value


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
    upstream_url: str | None  # only for admins, as it can contain keys
    upstream_transport: str | None
    upstream_token_header: str
    upstream_token_set: bool
    rate_limit_rpm: int
    require_api_key: bool  # the setting; see api_key_required for what applies
    api_key_required: bool
    api_key_count: int
    install_on_start: bool
    git_sync: bool
    git_url: str | None
    git_commit: str | None
    git_commit_message: str | None
    git_latest_commit: str | None
    git_checked_at: datetime | None
    git_error: str | None
    auto_start: bool
    restart_on_error: bool
    status: str
    pid: int | None
    restart_count: int
    last_error: str | None
    last_error_at: datetime | None
    group_ids: list[int]
    can_edit: bool = True  # for the person asking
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
