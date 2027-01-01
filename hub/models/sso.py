"""Single sign-on: connection settings, access rules and the people who signed in."""

from __future__ import annotations

import enum
import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hub.database import Base
from hub.models.base import TimestampMixin

_DISCOVERY_PATH = "/.well-known/openid-configuration"


class Role(enum.StrEnum):
    admin = "admin"
    user = "user"
    viewer = "viewer"


class Level(enum.StrEnum):
    """What a rule allows on a group or server. Compare by rank, not by the text."""

    none = "none"
    view = "view"
    edit = "edit"

    @property
    def rank(self) -> int:
        return list(Level).index(self)


def normalize_issuer_url(value: str) -> str:
    """Accept the issuer or its discovery address, and drop the trailing slash."""
    value = value.strip().removesuffix(_DISCOVERY_PATH).rstrip("/")
    if value:
        url = urlsplit(value)
        valid = url.scheme in ("http", "https") and url.hostname and url.port != 0
        if not valid or url.query or url.fragment:
            raise ValueError("Use an address like https://auth.example.com/application/o/mcp/")
        if url.username is not None or url.password is not None:
            raise ValueError("Use an address without credentials")
    return value


class SsoSettings(Base, TimestampMixin):
    """The single row of connection settings edited in the admin UI."""

    __tablename__ = "sso_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Shown on the login button, e.g. "Authentik"
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    issuer_url: Mapped[str] = mapped_column(Text, nullable=False)
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    client_secret: Mapped[str | None] = mapped_column(Text, nullable=True)  # encrypted
    scopes: Mapped[str] = mapped_column(Text, nullable=False)
    groups_claim: Mapped[str] = mapped_column(String(128), nullable=False)
    # Match email rules even if the provider does not mark the address as verified
    trust_email: Mapped[bool] = mapped_column(Boolean, nullable=False)


class SsoRule(Base, TimestampMixin):
    """Lets in the members of a provider group, or one email address, with a role and scope."""

    __tablename__ = "sso_rules"
    __table_args__ = (UniqueConstraint("kind", "value", name="uq_sso_rules_kind_value"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # group or email
    value: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    # Level for every group and server without a grant of its own, including future ones
    everything: Mapped[str] = mapped_column(String(8), nullable=False)
    grants: Mapped[list[SsoGrant]] = relationship(
        "SsoGrant", cascade="all, delete-orphan", lazy="selectin"
    )


class SsoGrant(Base, TimestampMixin):
    """The level a rule sets for one group or server, instead of its level for everything."""

    __tablename__ = "sso_grants"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(
        ForeignKey("sso_rules.id", name="fk_sso_grants_sso_rules", ondelete="CASCADE"), index=True
    )
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id", name="fk_sso_grants_groups", ondelete="CASCADE"), index=True
    )
    server_id: Mapped[int | None] = mapped_column(
        ForeignKey("mcp_servers.id", name="fk_sso_grants_mcp_servers", ondelete="CASCADE"),
        index=True,
    )
    level: Mapped[str] = mapped_column(String(8), nullable=False)


class SsoUser(Base, TimestampMixin):
    """Someone who signed in, as the provider described them the last time."""

    __tablename__ = "sso_users"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_sso_users_issuer_subject"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    issuer: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    groups: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON list
    blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @property
    def group_names(self) -> list[str]:
        return [str(name) for name in json.loads(self.groups)]


# ------------------------------------------------------------------ #
# Pydantic schemas                                                     #
# ------------------------------------------------------------------ #


_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SsoSettingsUpdate(BaseModel):
    enabled: bool | None = None
    display_name: Annotated[_Text, Field(max_length=64)] | None = None
    issuer_url: Annotated[str, AfterValidator(normalize_issuer_url)] | None = None
    client_id: Annotated[_Text, Field(max_length=512)] | None = None
    client_secret: SecretStr | None = None  # only sent to replace the stored one
    scopes: str | None = Field(default=None, max_length=512)
    groups_claim: Annotated[_Text, Field(max_length=128)] | None = None
    trust_email: bool | None = None

    @field_validator("scopes")
    @classmethod
    def require_openid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        scopes = value.split()
        if "openid" not in scopes:
            raise ValueError("Scopes must include openid")
        return " ".join(scopes)


class SsoSettingsRead(BaseModel):
    enabled: bool
    display_name: str
    issuer_url: str
    client_id: str
    client_secret_set: bool
    scopes: str
    groups_claim: str
    trust_email: bool
    redirect_uri: str  # to register at the provider
    password_login: bool
    admin_groups: list[str]  # from the environment
    locked: list[str]  # fields set by the environment
    problem: str | None


class SsoGrantItem(BaseModel):
    id: int
    level: Level


class SsoRuleWrite(BaseModel):
    kind: Literal["group", "email"]
    value: str = Field(..., min_length=1, max_length=320)
    role: Role
    everything: Level = Level.none
    groups: list[SsoGrantItem] = Field(default_factory=list)
    servers: list[SsoGrantItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def normalize(self) -> SsoRuleWrite:
        self.value = self.value.strip()
        if self.kind == "email":
            self.value = self.value.lower()
            if self.value.count("@") != 1 or self.value.startswith("@") or self.value[-1] == "@":
                raise ValueError("Enter one complete email address")
        if not self.value:
            raise ValueError("Enter a group name or an email address")
        if self.role is Role.admin:
            self.everything, self.groups, self.servers = Level.none, [], []
            return self
        if self.role is Role.viewer:
            self.everything = min(self.everything, Level.view, key=lambda level: level.rank)
            for item in (*self.groups, *self.servers):
                item.level = min(item.level, Level.view, key=lambda level: level.rank)
        levels = [self.everything, *(item.level for item in (*self.groups, *self.servers))]
        if all(level is Level.none for level in levels):
            raise ValueError("Choose at least one group or MCP server")
        return self


class SsoRuleRead(BaseModel):
    id: int
    kind: str
    value: str
    role: Role
    everything: Level
    groups: list[SsoGrantItem]
    servers: list[SsoGrantItem]

    @classmethod
    def from_rule(cls, rule: SsoRule) -> SsoRuleRead:
        return cls(
            id=rule.id,
            kind=rule.kind,
            value=rule.value,
            role=Role(rule.role),
            everything=Level(rule.everything),
            groups=[
                SsoGrantItem(id=grant.group_id, level=Level(grant.level))
                for grant in rule.grants
                if grant.group_id is not None
            ],
            servers=[
                SsoGrantItem(id=grant.server_id, level=Level(grant.level))
                for grant in rule.grants
                if grant.server_id is not None
            ],
        )


class SsoUserUpdate(BaseModel):
    blocked: bool


class SsoUserRead(BaseModel):
    id: int
    username: str
    name: str
    email: str
    email_verified: bool
    groups: list[str]
    role: Role | None  # None when no rule matches any more
    blocked: bool
    last_login_at: datetime

    @classmethod
    def from_user(cls, user: SsoUser, role: Role | None) -> SsoUserRead:
        seen = user.last_login_at
        return cls(
            id=user.id,
            username=user.username,
            name=user.name,
            email=user.email,
            email_verified=user.email_verified,
            groups=user.group_names,
            role=role,
            blocked=user.blocked,
            last_login_at=seen.replace(tzinfo=UTC) if seen.tzinfo is None else seen,
        )
