"""Log retrieval and SSE streaming endpoints."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from time import monotonic
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.api.responses import paginated
from hub.auth.access import Access
from hub.auth.admin import get_access, get_token_from_request, resolve_access
from hub.database import get_db
from hub.models.log_entry import LogEntry, LogEntryRead, LogStream
from hub.models.server import McpServer

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/logs", tags=["logs"])

AccessDep = Annotated[Access, Depends(get_access)]
DbDep = Annotated[AsyncSession, Depends(get_db)]

# Module-level queue registry: server_name → list of subscriber queues
# Populated by the process manager when new log lines arrive.
_log_subscribers: dict[str, list[asyncio.Queue[str]]] = {}
_ALL_LOGS_KEY = "*"
# How soon an open stream notices that someone was blocked or lost access
_ACCESS_CHECK_SECONDS = 60.0


def _serialize_log_entry(entry: LogEntry) -> dict[str, Any]:
    """Serialize a persisted log entry for SSE clients."""
    return LogEntryRead.model_validate(entry).model_dump(mode="json") | {"line": entry.raw}


def _publish_log_payload(server_name: str, payload: str) -> None:
    """Fan-out an already serialized log payload to matching SSE subscribers."""
    for subscriber_key in (server_name, _ALL_LOGS_KEY):
        subscribers = _log_subscribers.get(subscriber_key)
        if subscribers is None:
            continue

        dead: list[asyncio.Queue[str]] = []
        for q in subscribers:
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            subscribers.remove(q)


def publish_log_entry(entry: LogEntry) -> None:
    """Publish a persisted log entry to all SSE subscribers."""
    _publish_log_payload(entry.server_name, json.dumps(_serialize_log_entry(entry)))


def publish_log_line(server_name: str, line: str) -> None:
    """Publish a raw log line for callers that do not have a persisted LogEntry."""
    _publish_log_payload(server_name, json.dumps({"server": server_name, "line": line}))


async def write_hub_log(level: str, message: str, raw: str | None = None) -> None:
    """Persist and publish a hub-level application log entry."""
    from hub.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        entry = LogEntry(
            server_name="hub",
            stream=LogStream.hub.value,
            level=level,
            message=message,
            raw=raw or message,
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)

    publish_log_entry(entry)


@router.get("", summary="Query recent log entries from DB")
async def query_logs(
    access: AccessDep,
    db: DbDep,
    server_name: str | None = None,
    level: str | None = None,
    stream: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    from sqlalchemy import func

    q = select(LogEntry).order_by(LogEntry.timestamp.desc())
    if not access.is_admin:
        visible = select(McpServer.name).where(access.visible_servers())
        q = q.where(LogEntry.server_name.in_(visible))
    if server_name:
        q = q.where(LogEntry.server_name == server_name)
    if level:
        q = q.where(LogEntry.level == level)
    if stream:
        q = q.where(LogEntry.stream == stream)

    total_result = await db.execute(select(func.count()).select_from(q.subquery()))
    total = total_result.scalar_one()

    result = await db.execute(q.offset((page - 1) * page_size).limit(page_size))
    entries = result.scalars().all()
    return paginated(
        [LogEntryRead.model_validate(e) for e in entries],
        total=total,
        page=page,
        page_size=page_size,
    )


async def _visible_server_names(token: str, db: AsyncSession) -> set[str] | None:
    """Names of the servers whose logs this token may read; None means everything."""
    access = await resolve_access(token, db)
    if access.is_admin:
        return None
    names = await db.scalars(select(McpServer.name).where(access.visible_servers()))
    return set(names)


@router.get("/stream", summary="SSE stream of live log lines")
async def stream_logs(
    token: Annotated[str, Depends(get_token_from_request)],
    db: DbDep,
    server_name: str | None = None,
) -> StreamingResponse:
    """Open an SSE connection to receive live log output, optionally filtered by server."""
    first_visible = await _visible_server_names(token, db)
    if server_name and first_visible is not None and server_name not in first_visible:
        raise HTTPException(status_code=404, detail=f"Server '{server_name}' not found")
    # The stream outlives this request's work; do not keep a database connection for it.
    await db.close()

    async def _event_gen() -> AsyncGenerator[str, None]:
        from hub.database import AsyncSessionLocal

        visible = first_visible
        next_check = monotonic() + _ACCESS_CHECK_SECONDS
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=500)
        subscriber_key = server_name or _ALL_LOGS_KEY
        _log_subscribers.setdefault(subscriber_key, []).append(q)
        try:
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=25.0)
                except TimeoutError:
                    payload = None
                if monotonic() >= next_check:
                    try:
                        async with AsyncSessionLocal() as session:
                            visible = await _visible_server_names(token, session)
                    except HTTPException:
                        return
                    next_check = monotonic() + _ACCESS_CHECK_SECONDS
                if payload is None:
                    # Send a keep-alive comment
                    yield ": keep-alive\n\n"
                elif visible is None or _payload_server(payload) in visible:
                    yield f"data: {payload}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            subs = _log_subscribers.get(subscriber_key, [])
            if q in subs:
                subs.remove(q)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _payload_server(payload: str) -> str:
    data = json.loads(payload)
    return str(data.get("server_name") or data.get("server"))
