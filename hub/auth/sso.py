"""Effective single sign-on configuration, and how rules turn into access."""

from __future__ import annotations

from dataclasses import dataclass

import structlog
from cryptography.fernet import InvalidToken
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.auth.access import Access
from hub.config import get_settings
from hub.crypto import decrypt
from hub.models.sso import Role, SsoRule, SsoSettings, SsoUser, normalize_issuer_url

logger = structlog.get_logger(__name__)

CLIENT_SECRET_PURPOSE = "sso client secret"


@dataclass(frozen=True)
class SsoConfig:
    """Settings saved in the UI, with the environment taking precedence."""

    enabled: bool
    display_name: str
    issuer_url: str
    client_id: str
    client_secret: str
    scopes: str
    groups_claim: str
    trust_email: bool
    admin_groups: tuple[str, ...]
    locked: tuple[str, ...]

    @property
    def missing(self) -> list[str]:
        values = {
            "valid issuer address": self.issuer_url,
            "client ID": self.client_id,
            "client secret": self.client_secret,
        }
        return [name for name, value in values.items() if not value]

    @property
    def usable(self) -> bool:
        return self.enabled and not self.missing


async def load_sso_settings(db: AsyncSession) -> SsoSettings:
    """Return the saved settings, or unsaved defaults."""
    return await db.get(SsoSettings, 1) or SsoSettings(
        id=1,
        enabled=False,
        display_name="Authentik",
        issuer_url="",
        client_id="",
        client_secret=None,
        scopes="openid profile email",
        groups_claim="groups",
        trust_email=False,
    )


async def load_sso_config(db: AsyncSession) -> SsoConfig:
    env = get_settings()
    saved = await load_sso_settings(db)
    secret = env.sso_client_secret
    if not secret and saved.client_secret:
        try:
            secret = decrypt(saved.client_secret, CLIENT_SECRET_PURPOSE)
        except InvalidToken:
            logger.error("sso_client_secret_unreadable", hint="SECRET_KEY changed; enter it again")
    issuer_url = saved.issuer_url
    if env.sso_issuer_url:
        try:
            issuer_url = normalize_issuer_url(env.sso_issuer_url)
        except ValueError as exc:
            # A typo here must not stop the hub and with it every MCP server.
            logger.error("sso_issuer_url_invalid", error=str(exc))
            issuer_url = ""
    locked = {
        "enabled": env.sso_only,
        "issuer_url": env.sso_issuer_url,
        "client_id": env.sso_client_id,
        "client_secret": env.sso_client_secret,
    }
    return SsoConfig(
        enabled=env.sso_only or saved.enabled,
        display_name=saved.display_name,
        issuer_url=issuer_url,
        client_id=env.sso_client_id or saved.client_id,
        client_secret=secret,
        scopes=saved.scopes,
        groups_claim=saved.groups_claim,
        trust_email=saved.trust_email,
        admin_groups=tuple(env.sso_admin_groups_list),
        locked=tuple(name for name, value in locked.items() if value),
    )


async def sso_problem(db: AsyncSession, config: SsoConfig) -> str | None:
    """Explain what keeps an enabled single sign-on from letting an admin in."""
    if not config.enabled:
        return None
    if config.missing:
        return f"Single sign-on is on, but these are missing: {', '.join(config.missing)}."
    if not get_settings().sso_only or config.admin_groups:
        return None
    admin_rules = await db.scalar(
        select(func.count()).select_from(SsoRule).where(SsoRule.role == Role.admin.value)
    )
    if admin_rules:
        return None
    return "Single sign-on is the only way in, but nobody is an admin. Set SSO_ADMIN_GROUPS."


async def access_for_user(db: AsyncSession, user: SsoUser, config: SsoConfig) -> Access | None:
    """Return what the current rules allow this person, or None if they may not enter."""
    if user.blocked:
        return None
    groups = set(user.group_names)
    if groups.intersection(config.admin_groups):
        return Access.admin(user.username, user.id)
    email = user.email.lower() if user.email_verified or config.trust_email else None
    rules = (await db.execute(select(SsoRule))).scalars().all()
    matching = [
        rule
        for rule in rules
        if (rule.kind == "group" and rule.value in groups)
        or (rule.kind == "email" and email and rule.value == email)
    ]
    return Access.from_rules(user.username, user.id, matching) if matching else None
