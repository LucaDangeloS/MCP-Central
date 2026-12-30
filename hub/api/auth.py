"""Sign-in endpoints: the admin password and single sign-on."""

from __future__ import annotations

import json
import secrets
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any

import structlog
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.logs import publish_log_entry
from hub.api.responses import ok
from hub.auth import oidc
from hub.auth.access import Access
from hub.auth.admin import (
    create_access_token,
    create_refresh_token,
    create_sso_token,
    get_access,
    verify_admin_credentials,
)
from hub.auth.sso import SsoConfig, access_for_user, load_sso_config, sso_problem
from hub.config import get_settings
from hub.crypto import decrypt, encrypt
from hub.database import get_db
from hub.models.log_entry import LogEntry, LogStream
from hub.models.sso import SsoUser

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

DbDep = Annotated[AsyncSession, Depends(get_db)]

_COOKIE_PATH = "/api/v1/auth/sso"
_ATTEMPT_COOKIE = "mcp_sso_attempt"  # ties the provider's answer to this browser
_ATTEMPT_SECONDS = 600
_SESSION_COOKIE = "mcp_sso_session"  # hands the session to the UI without putting it in a URL
_SESSION_SECONDS = 60


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


@router.post("/token", response_model=TokenResponse, summary="Obtain admin JWT tokens")
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> TokenResponse:
    """Exchange admin username + password for access + refresh JWT tokens."""
    if get_settings().sso_only:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The password login is turned off. Use single sign-on.",
        )
    if not verify_admin_credentials(form.username, form.password):
        logger.warning("failed_admin_login", username=form.username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    logger.info("admin_login_success", username=form.username)
    return TokenResponse(
        access_token=create_access_token(form.username),
        refresh_token=create_refresh_token(form.username),
    )


@router.get("/options", summary="Which ways to sign in are available (no auth required)")
async def login_options(db: DbDep) -> dict[str, Any]:
    config = await load_sso_config(db)
    password_login = not get_settings().sso_only
    return ok(
        {
            "password_login": password_login,
            "sso_name": config.display_name if config.usable else None,
            # Only shown when there is no other way in, to explain the dead end.
            "problem": None if password_login else await sso_problem(db, config),
        }
    )


@router.get("/me", summary="Who is signed in")
async def who_am_i(access: Annotated[Access, Depends(get_access)]) -> dict[str, Any]:
    return ok({"username": access.username, "role": access.role, "user_id": access.user_id})


# ------------------------------------------------------------------ #
# Single sign-on                                                       #
# ------------------------------------------------------------------ #


def callback_url(request: Request) -> str:
    base = get_settings().service_url or str(request.base_url).rstrip("/")
    return f"{base}{_COOKIE_PATH}/callback"


def _set_cookie(response: Response, request: Request, name: str, value: str, age: int) -> None:
    response.set_cookie(
        name,
        encrypt(value, name),
        max_age=age,
        path=_COOKIE_PATH,
        secure=callback_url(request).startswith("https://"),
        httponly=True,
        samesite="lax",  # must survive the redirect back from the provider
    )


def _read_cookie(request: Request, name: str, age: int) -> str | None:
    try:
        return decrypt(request.cookies.get(name, ""), name, max_age=age)
    except InvalidToken:
        return None


def _to_login_page(query: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?{query}", status_code=status.HTTP_303_SEE_OTHER)
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(_ATTEMPT_COOKIE, path=_COOKIE_PATH)
    return response


async def _log(db: AsyncSession, level: str, message: str) -> None:
    """Record a sign-in on the Logs page, where an admin can see why someone was refused."""
    entry = LogEntry(
        server_name="hub", stream=LogStream.hub.value, level=level, message=message, raw=message
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    publish_log_entry(entry)


@router.get("/sso/login", summary="Send the browser to the identity provider")
async def sso_login(request: Request, db: DbDep) -> Response:
    config = await load_sso_config(db)
    if not config.usable:
        return _to_login_page("sso_error=unavailable")
    try:
        provider = await oidc.discover(config.issuer_url)
    except oidc.OidcError as exc:
        await _log(db, "error", f"Single sign-on failed: {exc}")
        return _to_login_page("sso_error=unavailable")
    attempt = oidc.LoginAttempt.start(callback_url(request))
    response = RedirectResponse(
        oidc.authorization_url(provider, config, attempt), status_code=status.HTTP_303_SEE_OTHER
    )
    response.headers["Cache-Control"] = "no-store"
    _set_cookie(response, request, _ATTEMPT_COOKIE, json.dumps(asdict(attempt)), _ATTEMPT_SECONDS)
    return response


async def _save_user(
    db: AsyncSession, claims: dict[str, Any], issuer: str, config: SsoConfig
) -> tuple[SsoUser, Access | None]:
    """Update what is known about this person. Strangers without access are not stored."""
    email = str(claims.get("email") or "")[:320]
    subject = str(claims["sub"])
    groups = claims.get(config.groups_claim)
    if isinstance(groups, str):
        groups = [groups]
    names = [name for name in groups if isinstance(name, str)] if isinstance(groups, list) else []

    found = select(SsoUser).where(SsoUser.issuer == issuer, SsoUser.subject == subject)
    user = await db.scalar(found) or SsoUser(issuer=issuer, subject=subject, blocked=False)
    user.username = str(claims.get("preferred_username") or email or subject)[:255]
    user.name = str(claims.get("name") or "")[:255]
    user.email = email
    user.email_verified = claims.get("email_verified") is True
    user.groups = json.dumps(names)
    user.last_login_at = datetime.now(UTC)
    access = await access_for_user(db, user, config)
    if access is not None:
        db.add(user)
        await db.flush()
    return user, access


@router.get("/sso/callback", summary="Return address for the identity provider")
async def sso_callback(
    request: Request,
    db: DbDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    saved = _read_cookie(request, _ATTEMPT_COOKIE, _ATTEMPT_SECONDS)
    attempt = oidc.LoginAttempt(**json.loads(saved)) if saved else None
    if (
        attempt is None
        or state is None
        or not secrets.compare_digest(state.encode(), attempt.state.encode())
    ):
        return _to_login_page("sso_error=expired")
    if error or not code:
        await _log(db, "warning", f"Single sign-on: the provider answered {str(error)[:200]!r}")
        return _to_login_page("sso_error=denied")

    config = await load_sso_config(db)
    if not config.usable:
        return _to_login_page("sso_error=unavailable")
    try:
        provider = await oidc.discover(config.issuer_url)
        claims = await oidc.fetch_claims(provider, config, code, attempt)
    except oidc.OidcError as exc:
        await _log(db, "error", f"Single sign-on failed: {exc}")
        return _to_login_page("sso_error=failed")

    user, access = await _save_user(db, claims, provider.issuer, config)
    if access is None:
        if user.blocked:
            reason = "this user is blocked"
        else:
            verified = "verified" if user.email_verified else "not verified"
            reason = (
                f"no access rule matches. Email: {user.email or 'none'} ({verified}). "
                f"Groups: {', '.join(user.group_names) or 'none'}"
            )
        await _log(db, "warning", f"Single sign-on refused for {user.username}: {reason}")
        return _to_login_page("sso_error=not_allowed")

    await _log(db, "info", f"{user.username} signed in with single sign-on as {access.role}")
    response = _to_login_page("sso=done")
    _set_cookie(response, request, _SESSION_COOKIE, create_sso_token(user), _SESSION_SECONDS)
    return response


@router.post("/sso/session", summary="Collect the session after signing in at the provider")
async def sso_session(request: Request, response: Response) -> dict[str, Any]:
    token = _read_cookie(request, _SESSION_COOKIE, _SESSION_SECONDS)
    if token is None:
        raise HTTPException(status_code=401, detail="The sign-in expired. Try again.")
    response.delete_cookie(_SESSION_COOKIE, path=_COOKIE_PATH)
    response.headers["Cache-Control"] = "no-store"
    return ok({"access_token": token})
