"""Admin JWT authentication."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

import bcrypt
import structlog
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from hub.auth.access import Access
from hub.auth.sso import access_for_user, load_sso_config
from hub.config import get_settings
from hub.database import get_db
from hub.models.sso import SsoUser

logger = structlog.get_logger(__name__)

_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")

TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_REFRESH = "refresh"


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def verify_admin_credentials(username: str, password: str) -> bool:
    """Verify username/password against configured admin credentials."""
    settings = get_settings()
    if username != settings.admin_username:
        return False
    # Compare against the raw password from settings.
    # In production the user sets ADMIN_PASSWORD in .env.
    return verify_password(password, hash_password(settings.admin_password))


def _make_token(
    sub: str, token_type: str, expire_minutes: int, sso_user_id: int | None = None
) -> str:
    settings = get_settings()
    expire = datetime.now(UTC) + timedelta(minutes=expire_minutes)
    payload: dict[str, object] = {
        "sub": sub,
        "type": token_type,
        "exp": expire,
        "iat": datetime.now(UTC),
    }
    if sso_user_id is not None:
        payload["sso_user_id"] = sso_user_id
    return str(jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm))


def create_access_token(username: str) -> str:
    settings = get_settings()
    return _make_token(username, TOKEN_TYPE_ACCESS, settings.access_token_expire_minutes)


def create_sso_token(user: SsoUser) -> str:
    minutes = get_settings().access_token_expire_minutes
    return _make_token(user.subject, TOKEN_TYPE_ACCESS, minutes, user.id)


def create_refresh_token(username: str) -> str:
    settings = get_settings()
    return _make_token(username, TOKEN_TYPE_REFRESH, settings.refresh_token_expire_minutes)


def _credentials_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def resolve_access(token: str, db: AsyncSession) -> Access:
    """Validate a session token and return what its owner may do right now.

    Rules, blocks and the login mode are looked up every time, so changing them
    also applies to people who are already signed in.
    """
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        logger.warning("jwt_validation_failed", error=str(exc))
        raise _credentials_error() from exc
    subject = payload.get("sub")
    if subject is None or payload.get("type") != TOKEN_TYPE_ACCESS:
        raise _credentials_error()

    user_id = payload.get("sso_user_id")
    if user_id is None:
        if settings.sso_only:
            raise _credentials_error()
        return Access.admin(subject)

    config = await load_sso_config(db)
    user = await db.get(SsoUser, user_id)
    if (
        not config.usable
        or user is None
        or user.subject != subject
        or user.issuer.rstrip("/") != config.issuer_url
    ):
        raise _credentials_error()
    access = await access_for_user(db, user, config)
    if access is None:
        raise _credentials_error()
    return access


async def get_access(
    token: Annotated[str, Depends(_oauth2_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Access:
    """FastAPI dependency — anyone signed in. The route must apply the scope itself."""
    return await resolve_access(token, db)


async def get_admin_access(access: Annotated[Access, Depends(get_access)]) -> Access:
    """FastAPI dependency — requires the admin role."""
    if not access.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can do this")
    return access


async def get_current_admin(access: Annotated[Access, Depends(get_admin_access)]) -> str:
    """FastAPI dependency — requires the admin role and returns the username."""
    return access.username


async def get_token_from_request(request: Request) -> str:
    """Read the session token from a bearer header or the `token` query parameter.

    Browser EventSource cannot set Authorization headers, so SSE endpoints use this dependency.
    """
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    token = request.query_params.get("token")
    if not token:
        raise _credentials_error()
    return token
