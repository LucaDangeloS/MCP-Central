"""MCP server process pool manager.

Responsibilities:
- Start / stop / restart MCP server subprocesses.
- Separate MCP messages from diagnostic output and persist diagnostics.
- Track process health and auto-restart with exponential backoff.
- Maintain an in-memory registry of running processes for the MCP proxy layer.
"""

from __future__ import annotations

import asyncio
import json
import traceback
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hub.config import get_settings
from hub.models.log_entry import LogEntry, LogLevel, LogStream
from hub.models.server import McpServer, ServerStatus
from hub.process.remote import RemoteServer
from hub.process.sandbox import (
    SandboxConfig,
    ServerRuntime,
    create_server_runtime,
    find_node_package_dir,
)

if TYPE_CHECKING:
    pass

logger = structlog.get_logger(__name__)


class _ServerProcess:
    """Wraps a running asyncio subprocess for one MCP server."""

    def __init__(
        self,
        server_name: str,
        config: SandboxConfig,
    ) -> None:
        self.server_name = server_name
        self.config = config
        self.proc: asyncio.subprocess.Process | None = None
        self.stdout_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
        self.log_queue: asyncio.Queue[tuple[LogStream, str]] = asyncio.Queue(maxsize=1000)
        self.stderr_tail: deque[str] = deque(maxlen=50)
        self.request_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task[None]] = []
        self.started_at: datetime | None = None

    @property
    def pid(self) -> int | None:
        if self.proc and self.proc.pid:
            return self.proc.pid
        return None

    @property
    def is_running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self) -> None:
        cmd = self.config.build_cmd()
        env = self.config.build_env()
        log = logger.bind(server_name=self.server_name)
        log.info("starting_process", cmd=cmd[0], module=self.config.entrypoint_module)

        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(self.config.server_dir),
            limit=get_settings().server_stdio_limit_mb * 1024 * 1024,
        )
        self.started_at = datetime.now(UTC)

        # Kick off background tasks to drain stdout and stderr pipes
        self._tasks = [
            asyncio.create_task(self._drain_pipe(self.proc.stdout, LogStream.stdout)),
            asyncio.create_task(self._drain_pipe(self.proc.stderr, LogStream.stderr)),
        ]
        log.info("process_started", pid=self.proc.pid)

    async def stop(self, timeout: float = 5.0) -> None:
        if self.proc is None:
            return
        log = logger.bind(server_name=self.server_name, pid=self.proc.pid)
        log.info("stopping_process")
        try:
            if self.proc.returncode is None:
                try:
                    self.proc.terminate()
                except ProcessLookupError:
                    log.info("process_already_exited_before_terminate")
                await asyncio.wait_for(self.proc.wait(), timeout=timeout)
        except TimeoutError:
            log.warning("process_did_not_stop_gracefully_killing")
            try:
                self.proc.kill()
            except ProcessLookupError:
                log.info("process_already_exited_before_kill")
            await asyncio.wait_for(self.proc.wait(), timeout=timeout)
        finally:
            if self._tasks:
                try:
                    await asyncio.wait_for(asyncio.gather(*self._tasks), timeout=timeout)
                except TimeoutError:
                    log.warning("stdio_drain_timeout")
            log.info("process_stopped", exit_code=self.proc.returncode)

    async def _drain_pipe(
        self,
        pipe: asyncio.StreamReader | None,
        stream: LogStream,
    ) -> None:
        if pipe is None:
            return
        try:
            while True:
                line_bytes = await pipe.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode(errors="replace").rstrip("\r\n")
                if stream is LogStream.stdout and self._is_rpc_message(line):
                    try:
                        self.stdout_queue.put_nowait(line)
                    except asyncio.QueueFull:
                        logger.warning("rpc_stdout_queue_full", server_name=self.server_name)
                        self.stdout_queue.get_nowait()
                        self.stdout_queue.put_nowait(line)
                    continue
                if stream is LogStream.stderr:
                    self.stderr_tail.append(line)
                await self.log_queue.put((stream, line))
        except Exception as exc:
            logger.error(
                "pipe_drain_error",
                server_name=self.server_name,
                stream=stream.value,
                error=str(exc),
                traceback=traceback.format_exc(),
            )

    @staticmethod
    def _is_rpc_message(line: str) -> bool:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            return False
        return isinstance(message, dict) and message.get("jsonrpc") == "2.0" and (
            isinstance(message.get("method"), str)
            or ("id" in message and ("result" in message or "error" in message))
        )

    @property
    def pipes_drained(self) -> bool:
        return all(task.done() for task in self._tasks)


class ProcessManager:
    """Manages the lifecycle of all MCP server subprocesses.

    One singleton instance per hub; stored on the FastAPI app state.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._processes: dict[str, _ServerProcess] = {}
        self.remote_servers: dict[str, RemoteServer] = {}
        self._health_tasks: dict[str, asyncio.Task[None]] = {}
        self._log_tasks: dict[str, asyncio.Task[None]] = {}
        self._settings = get_settings()
        self._lifecycle_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._start_semaphore = asyncio.Semaphore(self._settings.server_start_concurrency)

    # ------------------------------------------------------------------ #
    # Public lifecycle API                                                  #
    # ------------------------------------------------------------------ #

    async def start_all_auto_start(self) -> None:
        """Called at hub startup — start all servers with auto_start=True."""
        from sqlalchemy import select

        async with self._session_factory() as db:
            result = await db.execute(
                select(McpServer).where(
                    McpServer.auto_start.is_(True),
                )
            )
            servers = result.scalars().all()

        async def _start_with_error_logging(server: McpServer) -> None:
            try:
                await self.start_server(server.name)
            except Exception as exc:
                logger.error(
                    "auto_start_failed",
                    server_name=server.name,
                    error=str(exc),
                    traceback=traceback.format_exc(),
                )

        await asyncio.gather(*[_start_with_error_logging(server) for server in servers])

    async def start_server(self, server_name: str) -> None:
        """Start a registered MCP server by name."""
        async with self._lifecycle_locks[server_name]:
            await self._start_server_locked(server_name)

    async def _start_server_locked(self, server_name: str) -> None:
        async with self._start_semaphore:
            await self._start_server_unlocked(server_name)

    async def _start_server_unlocked(self, server_name: str) -> None:
        if server_name in self.remote_servers:
            return
        if server_name in self._processes and self._processes[server_name].is_running:
            logger.warning("start_server_already_running", server_name=server_name)
            return

        server = await self._load_server(server_name)
        if server is None:
            raise ValueError(f"Server '{server_name}' not found in database")

        await self._update_status(server_name, ServerStatus.starting, pid=None, last_error=None)

        if server.source_type == "proxy":
            await self._start_remote_server(server)
            return

        config = self._make_sandbox_config(server)

        # Ensure runtime dependencies exist. Codebase-backed servers refresh dependencies
        # on every start so active development picks up metadata changes.
        venv_dir = self._settings.servers_dir / server.path / ".venv"
        server_dir = self._settings.servers_dir / server.path
        runtime_dir = venv_dir
        if server.language != "python":
            package_dir = find_node_package_dir(server_dir, server.entrypoint_module) or server_dir
            runtime_dir = package_dir / "node_modules"
        if server.install_on_start and runtime_dir.exists():
            try:
                import shutil

                await asyncio.to_thread(shutil.rmtree, runtime_dir)
            except Exception as exc:
                tb = traceback.format_exc()
                logger.error(
                    "runtime_refresh_failed",
                    server_name=server_name,
                    error=str(exc),
                    traceback=tb,
                )
                await self._update_status(server_name, ServerStatus.error, last_error=tb)
                raise
        if not runtime_dir.exists():
            try:
                await create_server_runtime(
                    server_dir,
                    venv_dir,
                    self._server_runtime(server.language),
                    server.entrypoint_module,
                )
            except Exception as exc:
                tb = traceback.format_exc()
                logger.error(
                    "runtime_creation_failed",
                    server_name=server_name,
                    error=str(exc),
                    traceback=tb,
                )
                await self._update_status(server_name, ServerStatus.error, last_error=tb)
                raise

        sp = _ServerProcess(server_name=server_name, config=config)
        try:
            await sp.start()
        except Exception as exc:
            tb = traceback.format_exc()
            logger.error(
                "process_start_failed",
                server_name=server_name,
                error=str(exc),
                traceback=tb,
            )
            await self._update_status(server_name, ServerStatus.error, last_error=tb)
            raise

        self._processes[server_name] = sp
        self._log_tasks[server_name] = asyncio.create_task(self._capture_logs(server_name, sp))
        await self._update_status(server_name, ServerStatus.running, pid=sp.pid)

        try:
            await self._discover_tools(server_name)
        except Exception as exc:
            tb = traceback.format_exc()
            manifest_tools = self._parse_manifest_tools(server)
            if manifest_tools:
                self._get_mcp_router().register_tools(server_name, manifest_tools)
            logger.error(
                "tool_discovery_failed",
                server_name=server_name,
                error=str(exc),
                traceback=tb,
            )
            await self._update_status(
                server_name,
                ServerStatus.running,
                last_error=f"Tool discovery failed: {exc}\n{tb}",
            )

        # Start background tasks: log capture, health monitoring
        self._health_tasks[server_name] = asyncio.create_task(self._health_monitor(server_name, sp))

        logger.info("server_started", server_name=server_name, pid=sp.pid)

    async def _start_remote_server(self, server: McpServer) -> None:
        remote: RemoteServer | None = None
        try:
            remote = RemoteServer(server)
            tools = await remote.discover_tools()
        except Exception:
            details = traceback.format_exc()
            if remote:
                details = remote.redact(details)
            logger.error("remote_discovery_failed", server_name=server.name, traceback=details)
            await self._update_status(server.name, ServerStatus.error, last_error=details)
            raise RuntimeError(f"Remote MCP tool discovery failed:\n{details}") from None

        await self._update_status(server.name, ServerStatus.running, pid=None)
        self._get_mcp_router().register_tools(server.name, tools)
        self.remote_servers[server.name] = remote

    async def stop_server(self, server_name: str) -> None:
        """Stop a running MCP server."""
        async with self._lifecycle_locks[server_name]:
            await self._stop_server_unlocked(server_name)

    async def _stop_server_unlocked(self, server_name: str) -> None:
        if self.remote_servers.pop(server_name, None) is not None:
            self._get_mcp_router().unregister_server(server_name)
            await self._update_status(server_name, ServerStatus.stopped, pid=None)
            return
        sp = self._processes.get(server_name)
        if sp is None:
            return

        health_task = self._health_tasks.pop(server_name, None)
        if health_task:
            health_task.cancel()

        await sp.stop()
        await self._finish_log_capture(server_name)
        del self._processes[server_name]
        self._get_mcp_router().unregister_server(server_name)
        await self._update_status(server_name, ServerStatus.stopped, pid=None)
        logger.info("server_stopped", server_name=server_name)

    async def restart_server(self, server_name: str) -> None:
        """Stop then start an MCP server."""
        async with self._lifecycle_locks[server_name]:
            await self._stop_server_unlocked(server_name)
            await self._update_status(server_name, ServerStatus.restarting)
            await self._start_server_locked(server_name)

    async def stop_all(self) -> None:
        """Gracefully stop all running servers — called at hub shutdown."""
        async def _stop_with_error_logging(name: str) -> None:
            try:
                await self.stop_server(name)
            except Exception as exc:
                logger.error("stop_server_error", server_name=name, error=str(exc))

        names = [*self._processes, *self.remote_servers]
        await asyncio.gather(*[_stop_with_error_logging(name) for name in names])

    def get_process(self, server_name: str) -> _ServerProcess | None:
        return self._processes.get(server_name)

    def list_running(self) -> list[str]:
        local = [name for name, sp in self._processes.items() if sp.is_running]
        return [*local, *self.remote_servers]

    # ------------------------------------------------------------------ #
    # MCP stdio bridge — send a JSON-RPC message to the server             #
    # ------------------------------------------------------------------ #

    async def send_jsonrpc(self, server_name: str, message: str) -> str | None:
        """Write *message* to the server's stdin and await a stdout line.

        Returns the raw JSON-RPC response string, or None on timeout/error.
        Raises RuntimeError with the full stderr traceback if the process died.
        """
        remote = self.remote_servers.get(server_name)
        if remote is not None:
            return await remote.call(message)
        sp = self._processes.get(server_name)
        if sp is None or not sp.is_running:
            raise RuntimeError(f"Server '{server_name}' is not running")
        if sp.proc is None or sp.proc.stdin is None:
            raise RuntimeError(f"Server '{server_name}' stdin is not available")

        try:
            expected_id = json.loads(message).get("id")
        except json.JSONDecodeError:
            expected_id = None

        async with sp.request_lock:
            sp.proc.stdin.write((message + "\n").encode())
            await sp.proc.stdin.drain()

            try:
                loop = asyncio.get_running_loop()
                deadline = loop.time() + self._settings.server_request_timeout_seconds
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        raise TimeoutError
                    response = await asyncio.wait_for(sp.stdout_queue.get(), timeout=remaining)
                    if expected_id is None:
                        return response
                    try:
                        parsed = json.loads(response)
                    except json.JSONDecodeError:
                        logger.warning(
                            "discarding_non_json_stdout",
                            server_name=server_name,
                            raw=response,
                        )
                        continue
                    is_response = "result" in parsed or "error" in parsed
                    if parsed.get("id") == expected_id and is_response:
                        return response
                    logger.warning(
                        "discarding_unmatched_jsonrpc_response",
                        server_name=server_name,
                        expected_id=expected_id,
                        actual_id=parsed.get("id"),
                    )
            except TimeoutError as exc:
                raise RuntimeError(
                    f"Server '{server_name}' did not respond within "
                    f"{self._settings.server_request_timeout_seconds:g} seconds. "
                    f"Check stderr logs for errors."
                ) from exc

    async def send_jsonrpc_notification(self, server_name: str, message: str) -> None:
        """Write a JSON-RPC notification to the server's stdin without awaiting a response."""
        sp = self._processes.get(server_name)
        if sp is None or not sp.is_running:
            raise RuntimeError(f"Server '{server_name}' is not running")
        if sp.proc is None or sp.proc.stdin is None:
            raise RuntimeError(f"Server '{server_name}' stdin is not available")

        async with sp.request_lock:
            sp.proc.stdin.write((message + "\n").encode())
            await sp.proc.stdin.drain()

    # ------------------------------------------------------------------ #
    # Background tasks                                                      #
    # ------------------------------------------------------------------ #

    async def _capture_logs(self, server_name: str, sp: _ServerProcess) -> None:
        """Persist diagnostics in batches while the pipes are open and through EOF."""
        from hub.api.logs import publish_log_entry

        loop = asyncio.get_running_loop()
        while not sp.pipes_drained or not sp.log_queue.empty():
            lines: dict[LogStream, list[str]] = defaultdict(list)
            deadline = loop.time() + 0.25
            for _ in range(50):
                try:
                    if sp.log_queue.empty():
                        if sp.pipes_drained or loop.time() >= deadline:
                            break
                        async with asyncio.timeout_at(deadline):
                            stream, line = await sp.log_queue.get()
                    else:
                        stream, line = sp.log_queue.get_nowait()
                except TimeoutError:
                    break
                lines[stream].append(line)

            if not lines:
                continue
            entries = []
            for stream, stream_lines in lines.items():
                raw = "\n".join(stream_lines)
                failed = stream is LogStream.stderr and any(
                    term in raw for term in ("Error", "Exception", "Traceback", "CRITICAL")
                )
                entries.append(LogEntry(
                    server_name=server_name,
                    stream=stream.value,
                    level=LogLevel.error.value if failed else LogLevel.info.value,
                    message=stream_lines[0],
                    raw=raw,
                ))

            async with self._session_factory() as db:
                db.add_all(entries)
                await db.commit()
            for entry in entries:
                publish_log_entry(entry)

    async def _finish_log_capture(self, server_name: str) -> None:
        task = self._log_tasks.pop(server_name, None)
        if task is not None:
            try:
                await task
            except Exception:
                logger.exception("diagnostic_log_capture_failed", server_name=server_name)

    async def _health_monitor(self, server_name: str, sp: _ServerProcess) -> None:
        """Monitor process liveness and auto-restart with exponential backoff."""
        settings = get_settings()
        retry_count = 0
        backoff = settings.server_restart_backoff_seconds

        try:
            while True:
                await asyncio.sleep(settings.server_health_check_interval)

                if not sp.is_running:
                    exit_code = sp.proc.returncode if sp.proc else None
                    stderr_lines = list(sp.stderr_tail)
                    last_error = (
                        f"Process exited with code {exit_code}\n" + "\n".join(stderr_lines)
                    )

                    logger.error(
                        "server_process_died",
                        server_name=server_name,
                        exit_code=exit_code,
                        restart_attempt=retry_count + 1,
                        last_stderr_tail="\n".join(stderr_lines[-20:]),
                    )

                    await self._update_status(
                        server_name, ServerStatus.error, last_error=last_error
                    )

                    server = await self._load_server(server_name)
                    if server is None or not server.restart_on_error:
                        logger.info(
                            "server_restart_on_error_disabled",
                            server_name=server_name,
                        )
                        return

                    if retry_count >= settings.server_restart_max_retries:
                        logger.error(
                            "server_max_retries_exceeded",
                            server_name=server_name,
                            max_retries=settings.server_restart_max_retries,
                        )
                        return

                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 120.0)  # cap at 2 minutes
                    retry_count += 1

                    try:
                        async with self._lifecycle_locks[server_name]:
                            await self._forget_dead_process_unlocked(server_name, sp)
                            await self._start_server_locked(server_name)
                            # Reset backoff on successful restart
                            backoff = settings.server_restart_backoff_seconds
                    except Exception as exc:
                        logger.error(
                            "server_restart_failed",
                            server_name=server_name,
                            attempt=retry_count,
                            error=str(exc),
                            traceback=traceback.format_exc(),
                        )
                    return  # health monitor for the old sp ends; new one started by start_server

        except asyncio.CancelledError:
            pass

    async def _forget_dead_process_unlocked(
        self,
        server_name: str,
        sp: _ServerProcess,
    ) -> None:
        """Remove stale bookkeeping before auto-restarting a dead child process."""
        if self._processes.get(server_name) is not sp:
            return
        await sp.stop()
        await self._finish_log_capture(server_name)
        self._processes.pop(server_name, None)
        self._get_mcp_router().unregister_server(server_name)

    # ------------------------------------------------------------------ #
    # Helpers                                                               #
    # ------------------------------------------------------------------ #

    def _make_sandbox_config(self, server: McpServer) -> SandboxConfig:
        settings = self._settings
        server_dir = settings.servers_dir / server.path
        venv_dir = server_dir / ".venv"
        try:
            env_vars: dict[str, str] = json.loads(server.env_vars) if server.env_vars else {}
        except Exception:
            env_vars = {}

        return SandboxConfig(
            server_name=server.name,
            server_dir=server_dir,
            entrypoint_module=server.entrypoint_module,
            venv_dir=venv_dir,
            env_vars=env_vars,
            proxy_port=settings.proxy_port,
            max_memory_mb=settings.server_max_memory_mb,
            language=self._server_runtime(server.language),
            launch_command=server.launch_command,
            launch_args=self._parse_launch_args(server),
        )

    def _server_runtime(self, language: str) -> ServerRuntime:
        if language == "javascript":
            return "javascript"
        if language == "typescript":
            return "typescript"
        return "python"

    def _parse_launch_args(self, server: McpServer) -> list[str]:
        try:
            parsed = json.loads(server.launch_args)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            return []
        return [str(arg) for arg in parsed]

    def _get_mcp_router(self) -> Any:
        from hub.mcp.router import McpRouter

        if not hasattr(self, "_mcp_router"):
            self._mcp_router = McpRouter(self)
        return self._mcp_router

    def _parse_manifest_tools(self, server: McpServer) -> list[dict[str, Any]]:
        try:
            parsed = json.loads(server.manifest_tools)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            return []
        return [tool for tool in parsed if isinstance(tool, dict) and tool.get("name")]

    async def _discover_tools(self, server_name: str) -> None:
        """Initialize a child MCP server and register its tool definitions."""
        initialize_request = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "mcp-central-initialize",
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "MCP Central", "version": "0.1.1"},
                },
            }
        )
        initialize_raw = await self.send_jsonrpc(server_name, initialize_request)
        if initialize_raw is None:
            raise RuntimeError("initialize returned no response")
        initialize_response = json.loads(initialize_raw)
        if "error" in initialize_response:
            raise RuntimeError(f"initialize failed: {initialize_response['error']}")

        await self.send_jsonrpc_notification(
            server_name,
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        )

        list_request = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": "mcp-central-tools-list",
                "method": "tools/list",
                "params": {},
            }
        )
        tools_raw = await self.send_jsonrpc(server_name, list_request)
        if tools_raw is None:
            raise RuntimeError("tools/list returned no response")
        tools_response = json.loads(tools_raw)
        if "error" in tools_response:
            raise RuntimeError(f"tools/list failed: {tools_response['error']}")

        tools = tools_response.get("result", {}).get("tools", [])
        if not isinstance(tools, list):
            raise RuntimeError("tools/list response did not contain a tools array")
        self._get_mcp_router().register_tools(server_name, tools)

    async def _load_server(self, server_name: str) -> McpServer | None:
        from sqlalchemy import select

        async with self._session_factory() as db:
            result = await db.execute(
                select(McpServer).where(
                    McpServer.name == server_name,
                )
            )
            return result.scalar_one_or_none()

    async def _update_status(
        self,
        server_name: str,
        status: ServerStatus,
        pid: int | None = ...,  # type: ignore[assignment]
        last_error: str | None = ...,  # type: ignore[assignment]
    ) -> None:
        from sqlalchemy import select

        async with self._session_factory() as db:
            result = await db.execute(
                select(McpServer).where(McpServer.name == server_name)
            )
            server = result.scalar_one_or_none()
            if server is None:
                return

            server.status = status.value
            if pid is not ...:  # type: ignore[comparison-overlap]
                server.pid = pid
            if last_error is not ...:  # type: ignore[comparison-overlap]
                server.last_error = last_error
                server.last_error_at = datetime.now(UTC) if last_error else None
            if status == ServerStatus.running:
                server.restart_count += 1

            await db.commit()
