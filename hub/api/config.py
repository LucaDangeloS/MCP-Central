"""Runtime configuration exposed to the admin UI."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from hub.api.responses import ok
from hub.auth.access import Access
from hub.auth.admin import get_access
from hub.config import get_settings

router = APIRouter(prefix="/config", tags=["config"])

AccessDep = Annotated[Access, Depends(get_access)]


@router.get("", summary="Runtime UI configuration")
async def get_runtime_config(
    _access: AccessDep,
    request: Request,
) -> dict[str, Any]:
    settings = get_settings()
    service_url = settings.service_url or str(request.base_url).rstrip("/")
    return ok({"service_url": service_url})
