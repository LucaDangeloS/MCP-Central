"""Statistics endpoints for the dashboard."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.responses import ok
from hub.auth.access import Access
from hub.auth.admin import get_access
from hub.database import get_db
from hub.models.log_entry import LogEntry, LogLevel
from hub.models.server import McpServer, ServerStatus
from hub.models.tool_call import ToolCallCount

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/stats", tags=["stats"])

AccessDep = Annotated[Access, Depends(get_access)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


@router.get("", summary="Dashboard statistics overview")
async def get_stats(
    access: AccessDep,
    db: DbDep,
) -> dict[str, Any]:
    # Hub logs and counts of deleted servers are only for admins
    visible_names = select(McpServer.name).where(access.visible_servers())
    log_scope = true() if access.is_admin else LogEntry.server_name.in_(visible_names)
    tool_scope = true() if access.is_admin else ToolCallCount.server_name.in_(visible_names)

    # Server counts by status
    status_counts_result = await db.execute(
        select(McpServer.status, func.count().label("count"))
        .where(access.visible_servers())
        .group_by(McpServer.status)
    )
    status_counts: dict[str, int] = {
        str(status): int(count)
        for status, count in status_counts_result.all()
    }

    total_servers = sum(status_counts.values())
    running_servers = status_counts.get(ServerStatus.running.value, 0)
    error_servers = status_counts.get(ServerStatus.error.value, 0)
    stopped_servers = status_counts.get(ServerStatus.stopped.value, 0)

    # Error log count in last hour
    one_hour_ago = datetime.now(UTC) - timedelta(hours=1)
    error_count_result = await db.execute(
        select(func.count())
        .select_from(LogEntry)
        .where(
            LogEntry.level == LogLevel.error.value,
            LogEntry.timestamp >= one_hour_ago,
            log_scope,
        )
    )
    errors_last_hour = error_count_result.scalar_one()

    # Total log lines per server (last 24h)
    since_24h = datetime.now(UTC) - timedelta(hours=24)
    log_activity_result = await db.execute(
        select(LogEntry.server_name, func.count().label("count"))
        .where(LogEntry.timestamp >= since_24h, log_scope)
        .group_by(LogEntry.server_name)
    )
    log_activity = {
        str(server_name): int(count)
        for server_name, count in log_activity_result.all()
    }

    tool_call_result = await db.execute(
        select(ToolCallCount.server_name, func.sum(ToolCallCount.call_count).label("count"))
        .where(tool_scope)
        .group_by(ToolCallCount.server_name)
        .order_by(func.sum(ToolCallCount.call_count).desc())
    )
    tool_calls_by_server = {
        str(server_name): int(count or 0)
        for server_name, count in tool_call_result.all()
    }

    return ok(
        {
            "servers": {
                "total": total_servers,
                "running": running_servers,
                "error": error_servers,
                "stopped": stopped_servers,
                "by_status": status_counts,
            },
            "logs": {
                "errors_last_hour": errors_last_hour,
                "activity_last_24h": log_activity,
            },
            "tools": {
                "calls_by_server": tool_calls_by_server,
                "total_calls": sum(tool_calls_by_server.values()),
            },
        }
    )


@router.get("/health", summary="Hub health check (no auth required)", include_in_schema=True)
async def health_check() -> dict[str, Any]:
    """Lightweight health probe used by Docker's healthcheck and load balancers."""
    return {"status": "ok", "timestamp": datetime.now(UTC).isoformat()}
