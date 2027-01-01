"""Single sign-on settings, access rules and users, for admins."""

from __future__ import annotations

from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.auth import callback_url
from hub.api.responses import ok, paginated
from hub.auth import oidc
from hub.auth.access import Access
from hub.auth.admin import get_admin_access
from hub.auth.api_keys import delete_personal_key
from hub.auth.sso import (
    CLIENT_SECRET_PURPOSE,
    access_for_user,
    load_sso_config,
    load_sso_settings,
    sso_problem,
)
from hub.config import get_settings
from hub.crypto import encrypt
from hub.database import get_db
from hub.models.api_key import ApiKey
from hub.models.group import Group
from hub.models.server import McpServer
from hub.models.sso import (
    SsoGrant,
    SsoRule,
    SsoRuleRead,
    SsoRuleWrite,
    SsoSettingsRead,
    SsoSettingsUpdate,
    SsoUser,
    SsoUserRead,
    SsoUserUpdate,
)

logger = structlog.get_logger(__name__)


router = APIRouter(prefix="/sso", tags=["sso"], dependencies=[Depends(get_admin_access)])

AdminDep = Annotated[Access, Depends(get_admin_access)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


async def _require_working_login(db: AsyncSession) -> None:
    """Refuse a change that would leave single sign-on on but unable to let an admin in."""
    problem = await sso_problem(db, await load_sso_config(db))
    if problem:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=problem)


# Changes below are committed before answering: FastAPI would otherwise do it after the response,
# and "blocked" has to mean blocked by the time the admin reads it.

# ------------------------------------------------------------------ #
# Connection                                                           #
# ------------------------------------------------------------------ #


async def _read_settings(db: AsyncSession, request: Request) -> SsoSettingsRead:
    config = await load_sso_config(db)
    return SsoSettingsRead(
        enabled=config.enabled,
        display_name=config.display_name,
        issuer_url=config.issuer_url,
        client_id=config.client_id,
        client_secret_set=bool(config.client_secret),
        scopes=config.scopes,
        groups_claim=config.groups_claim,
        trust_email=config.trust_email,
        redirect_uri=callback_url(request),
        password_login=not get_settings().sso_only,
        admin_groups=list(config.admin_groups),
        locked=list(config.locked),
        problem=await sso_problem(db, config),
    )


@router.get("", summary="Get the single sign-on settings")
async def get_sso(db: DbDep, request: Request) -> dict[str, Any]:
    return ok(await _read_settings(db, request))


@router.patch("", summary="Change the single sign-on settings")
async def update_sso(
    payload: SsoSettingsUpdate, admin: AdminDep, db: DbDep, request: Request
) -> dict[str, Any]:
    locked = payload.model_fields_set.intersection((await load_sso_config(db)).locked)
    if locked:
        raise HTTPException(
            status_code=422,
            detail=f"Set by the environment, so not editable: {', '.join(sorted(locked))}",
        )
    settings = await load_sso_settings(db)
    db.add(settings)
    for field, value in payload.model_dump(exclude_none=True, exclude={"client_secret"}).items():
        setattr(settings, field, value)
    if payload.client_secret and (secret := payload.client_secret.get_secret_value().strip()):
        settings.client_secret = encrypt(secret, CLIENT_SECRET_PURPOSE)
    await db.flush()
    await _require_working_login(db)
    await db.commit()
    logger.info("sso_settings_updated", by=admin.username, fields=sorted(payload.model_fields_set))
    return ok(await _read_settings(db, request))


class CheckResult(BaseModel):
    name: str
    status: Literal["ok", "warning", "error"]
    detail: str


@router.post("/check", summary="Test the saved connection to the identity provider")
async def check_sso(db: DbDep, request: Request) -> dict[str, Any]:
    config = await load_sso_config(db)
    if config.missing:
        detail = f"Missing: {', '.join(config.missing)}"
        return ok([CheckResult(name="Settings", status="error", detail=detail)])

    results: list[CheckResult] = []
    redirect_uri = callback_url(request)
    if not get_settings().service_url:
        results.append(
            CheckResult(
                name="Hub address",
                status="warning",
                detail=f"SERVICE_URL is not set, so {redirect_uri} is a guess from this request.",
            )
        )
    try:
        provider = await oidc.discover(config.issuer_url)
        results.append(CheckResult(name="Provider", status="ok", detail=provider.issuer))
    except oidc.OidcError as exc:
        results.append(CheckResult(name="Provider", status="error", detail=str(exc)))
        return ok(results)
    if not provider.token_endpoint.startswith("https://"):
        results.append(
            CheckResult(
                name="Encryption",
                status="warning",
                detail="The provider uses http, so passwords and tokens travel unprotected.",
            )
        )
    try:
        keys = await oidc.load_signing_keys(provider)
        results.append(
            CheckResult(name="Signing keys", status="ok", detail=f"{len(keys)} published")
        )
    except oidc.OidcError as exc:
        results.append(CheckResult(name="Signing keys", status="error", detail=str(exc)))
    try:
        accepted = await oidc.check_credentials(provider, config, redirect_uri)
        results.append(
            CheckResult(name="Client ID and secret", status="ok", detail="Accepted")
            if accepted
            else CheckResult(
                name="Client ID and secret",
                status="error",
                detail=f"Refused. Check both, and that the provider allows {redirect_uri}",
            )
            if accepted is False
            else CheckResult(
                name="Client ID and secret",
                status="warning",
                detail="The provider's answer does not say whether they are right.",
            )
        )
    except oidc.OidcError as exc:
        results.append(
            CheckResult(name="Client ID and secret", status="error", detail=str(exc))
        )
    if not config.admin_groups and not await db.scalar(select(func.count(SsoRule.id))):
        results.append(
            CheckResult(
                name="Access rules",
                status="warning",
                detail="There are none yet, so nobody can sign in.",
            )
        )
    return ok(results)


# ------------------------------------------------------------------ #
# Access rules                                                         #
# ------------------------------------------------------------------ #


async def _get_rule_or_404(db: AsyncSession, rule_id: int) -> SsoRule:
    rule = await db.get(SsoRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access rule not found")
    return rule


async def _fill_rule(db: AsyncSession, rule: SsoRule, payload: SsoRuleWrite) -> None:
    clash = await db.scalar(
        select(SsoRule.id).where(SsoRule.kind == payload.kind, SsoRule.value == payload.value)
    )
    if clash is not None and clash != rule.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"There is already a rule for {payload.value}",
        )
    # The last entry wins if an ID is listed twice.
    groups = {item.id: item.level.value for item in payload.groups}
    servers = {item.id: item.level.value for item in payload.servers}
    known_groups = set(await db.scalars(select(Group.id).where(Group.id.in_(groups))))
    known_servers = set(await db.scalars(select(McpServer.id).where(McpServer.id.in_(servers))))
    if known_groups != groups.keys() or known_servers != servers.keys():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="A selected group or server no longer exists",
        )
    rule.kind = payload.kind
    rule.value = payload.value
    rule.role = payload.role.value
    rule.everything = payload.everything.value
    rule.grants = [SsoGrant(group_id=gid, level=level) for gid, level in groups.items()] + [
        SsoGrant(server_id=sid, level=level) for sid, level in servers.items()
    ]
    db.add(rule)
    await db.flush()


@router.get("/rules", summary="List access rules")
async def list_rules(db: DbDep) -> dict[str, Any]:
    rules = await db.scalars(select(SsoRule).order_by(SsoRule.kind.desc(), SsoRule.value))
    return ok([SsoRuleRead.from_rule(rule) for rule in rules])


@router.post("/rules", status_code=status.HTTP_201_CREATED, summary="Add an access rule")
async def create_rule(payload: SsoRuleWrite, admin: AdminDep, db: DbDep) -> dict[str, Any]:
    rule = SsoRule()
    await _fill_rule(db, rule, payload)
    await db.commit()
    logger.info("sso_rule_created", by=admin.username, kind=rule.kind, value=rule.value)
    return ok(SsoRuleRead.from_rule(rule))


@router.put("/rules/{rule_id}", summary="Change an access rule")
async def update_rule(
    rule_id: int, payload: SsoRuleWrite, admin: AdminDep, db: DbDep
) -> dict[str, Any]:
    rule = await _get_rule_or_404(db, rule_id)
    await _fill_rule(db, rule, payload)
    await _require_working_login(db)
    await db.commit()
    logger.info("sso_rule_updated", by=admin.username, kind=rule.kind, value=rule.value)
    return ok(SsoRuleRead.from_rule(rule))


@router.delete(
    "/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an access rule"
)
async def delete_rule(rule_id: int, admin: AdminDep, db: DbDep) -> None:
    rule = await _get_rule_or_404(db, rule_id)
    await db.delete(rule)
    await db.flush()
    await _require_working_login(db)
    await db.commit()
    logger.info("sso_rule_deleted", by=admin.username, kind=rule.kind, value=rule.value)


# ------------------------------------------------------------------ #
# Users                                                                #
# ------------------------------------------------------------------ #


async def _get_user_or_404(db: AsyncSession, user_id: int) -> SsoUser:
    user = await db.get(SsoUser, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


async def _read_user(db: AsyncSession, user: SsoUser) -> SsoUserRead:
    access = await access_for_user(db, user, await load_sso_config(db))
    return SsoUserRead.from_user(user, access.role if access else None)


@router.get("/users", summary="List people who signed in")
async def list_users(
    db: DbDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    total = await db.scalar(select(func.count(SsoUser.id))) or 0
    users = await db.scalars(
        select(SsoUser)
        .order_by(SsoUser.last_login_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return paginated(
        [await _read_user(db, user) for user in users.all()],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch("/users/{user_id}", summary="Block or unblock someone")
async def update_user(
    user_id: int, payload: SsoUserUpdate, admin: AdminDep, db: DbDep
) -> dict[str, Any]:
    user = await _get_user_or_404(db, user_id)
    if payload.blocked and user.id == admin.user_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="You cannot block yourself"
        )
    user.blocked = payload.blocked
    await db.commit()
    logger.info("sso_user_updated", by=admin.username, user=user.username, blocked=user.blocked)
    return ok(await _read_user(db, user))


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Forget someone and delete their API keys",
)
async def delete_user(user_id: int, admin: AdminDep, db: DbDep) -> None:
    """They can sign in again if a rule still matches; block them to keep them out."""
    user = await _get_user_or_404(db, user_id)
    if user.id == admin.user_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="You cannot delete yourself"
        )
    for key in (await db.scalars(select(ApiKey).where(ApiKey.owner_id == user.id))).all():
        await delete_personal_key(db, key)
    await db.flush()
    await db.delete(user)
    await db.commit()
    logger.info("sso_user_deleted", by=admin.username, user=user.username)
