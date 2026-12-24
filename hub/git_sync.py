"""Keep deployed MCP servers up to date with their Forgejo repositories.

Each server listed in GIT_SYNC_SERVERS follows the repository of the same name. A new commit is
installed in place of the running code, and the previous code comes back if it does not start.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import traceback
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hub.api.logs import write_hub_log
from hub.api.upload import (
    _detect_language,
    _entrypoint_module,
    _launch_command,
    _manifest_tools,
    _script_path,
    _validate_dependency_metadata,
    _validate_manifest,
)
from hub.config import Settings
from hub.models.server import McpServer, ServerStatus
from hub.process.manager import ProcessManager

logger = structlog.get_logger(__name__)


class GitSync:
    """Polls Forgejo and updates the configured MCP servers one at a time."""

    def __init__(
        self,
        settings: Settings,
        manager: ProcessManager,
        session_factory: async_sessionmaker[AsyncSession],
        transport: httpx.AsyncBaseTransport | None = None,
        settle_seconds: float = 3.0,
    ) -> None:
        self._settings = settings
        self._manager = manager
        self._session_factory = session_factory
        self._transport = transport
        self._settle_seconds = settle_seconds
        self._state_file = settings.data_dir / "git-sync.json"
        self._deployed: dict[str, str] = {}
        # Kept in memory only, so restarting the hub tries a failed commit again.
        self._failed: dict[str, str] = {}

    async def prepare(self) -> None:
        """Load the deployed commits and undo any update the last shutdown interrupted."""
        if self._state_file.exists():
            self._deployed = json.loads(await asyncio.to_thread(self._state_file.read_text))
        for name in self._settings.git_sync_servers_list:
            if self._previous_dir(name).exists():
                await asyncio.to_thread(self._restore, name)
                logger.warning("git_sync_restored_interrupted_update", server_name=name)

    async def run(self) -> None:
        """Check for new commits until cancelled."""
        while True:
            await self.check_all()
            await asyncio.sleep(self._settings.git_sync_interval_seconds)

    async def check_all(self) -> None:
        async with httpx.AsyncClient(
            base_url=f"{self._settings.git_sync_url}/api/v1/repos/{self._settings.git_sync_owner}",
            headers={"Authorization": f"token {self._settings.git_sync_token}"},
            timeout=30,
            transport=self._transport,
        ) as client:
            for name in self._settings.git_sync_servers_list:
                try:
                    await self._check(client, name)
                except Exception as exc:
                    # One unreachable repository must not stop the others.
                    logger.error("git_sync_check_failed", server_name=name, error=str(exc))
                    await write_hub_log(
                        "error", f"git_sync {name}: check failed: {exc}", traceback.format_exc()
                    )

    async def _check(self, client: httpx.AsyncClient, name: str) -> None:
        response = await client.get(f"/{name}/branches/{self._settings.git_sync_branch}")
        response.raise_for_status()
        commit = str(response.json()["commit"]["id"])
        if commit in (self._deployed.get(name), self._failed.get(name)):
            return

        server = await self._load(name)
        if server is None:
            raise ValueError(f"server '{name}' is not registered in MCP Central")
        if server.status == ServerStatus.stopped.value:
            return  # Stopped on purpose: update it once it is started again.

        archive = await client.get(f"/{name}/archive/{commit}.zip")
        archive.raise_for_status()
        try:
            manifest = await asyncio.to_thread(self._unpack, name, archive.content)
            self._check_run_settings(server, manifest)
            await self._install(name)
        except Exception as exc:
            self._failed[name] = commit
            await asyncio.to_thread(shutil.rmtree, self._new_dir(name), True)
            raise RuntimeError(f"commit {commit[:7]} was not installed: {exc}") from exc

        await self._save_metadata(name, manifest)
        self._deployed[name] = commit
        await asyncio.to_thread(self._write_state)
        logger.info("git_sync_updated", server_name=name, commit=commit)
        await write_hub_log("info", f"git_sync {name}: updated to {commit[:7]}")

    async def _install(self, name: str) -> None:
        """Swap in the new code, or bring the previous code back if it does not start."""
        await self._manager.stop_server(name)
        await asyncio.to_thread(self._swap_in, name)
        try:
            await self._start_and_verify(name)
        except Exception:
            await self._manager.stop_server(name)
            await asyncio.to_thread(self._restore, name)
            await self._manager.start_server(name)
            raise
        await asyncio.to_thread(shutil.rmtree, self._previous_dir(name))

    async def _start_and_verify(self, name: str) -> None:
        await self._manager.start_server(name)
        await asyncio.sleep(self._settle_seconds)
        process = self._manager.get_process(name)
        server = await self._load(name)
        if server is not None and server.last_error:
            raise RuntimeError(server.last_error)
        if process is None or not process.is_running:
            raise RuntimeError("the server stopped after starting")

    def _unpack(self, name: str, content: bytes) -> dict[str, Any]:
        """Extract the archive next to the live code and return its validated manifest."""
        target = self._new_dir(name)
        shutil.rmtree(target, ignore_errors=True)
        files: dict[str, bytes] = {}
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for entry in archive.infolist():
                # Forgejo puts everything inside one folder named after the repository.
                parts = PurePosixPath(entry.filename).parts[1:]
                if entry.is_dir() or not parts:
                    continue
                if ".." in parts or entry.filename.startswith("/"):
                    raise ValueError(f"unsafe path in archive: {entry.filename}")
                files["/".join(parts)] = archive.read(entry)

        manifest: dict[str, Any] = json.loads(files.get("manifest.json", b"{}"))
        errors = _validate_manifest(manifest)
        if errors:
            raise ValueError("; ".join(errors))
        if manifest["name"] != name:
            raise ValueError(f"manifest.json is for '{manifest['name']}', not '{name}'")
        script = _script_path(manifest)
        if script not in files:
            raise ValueError(f"entrypoint '{script}' is missing")
        names = list(files)
        problem = _validate_dependency_metadata(
            names, _detect_language(manifest, names), script, bool(manifest.get("command"))
        )
        if problem:
            raise ValueError(problem)

        for file_name, data in files.items():
            path = target / file_name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return manifest

    @staticmethod
    def _check_run_settings(server: McpServer, manifest: dict[str, Any]) -> None:
        """How a server is launched is changed by hand, not by a commit."""
        language = _detect_language(manifest, [])
        command, args = _launch_command(manifest)
        wanted = (language.value, _entrypoint_module(manifest, language), command, args)
        current = (
            server.language,
            server.entrypoint_module,
            server.launch_command,
            json.loads(server.launch_args or "[]"),
        )
        if wanted != current:
            raise ValueError("the launch settings changed; upload this version by hand")

    async def _save_metadata(self, name: str, manifest: dict[str, Any]) -> None:
        # Settings (env_vars) stay as they are: adding a new one as "" instead of leaving it
        # unset can crash a server the next time it starts.
        async with self._session_factory() as db:
            server = (
                await db.execute(select(McpServer).where(McpServer.name == name))
            ).scalar_one()
            server.description = str(manifest.get("description", ""))
            server.manifest_tools = json.dumps(_manifest_tools(manifest))
            await db.commit()

    async def _load(self, name: str) -> McpServer | None:
        async with self._session_factory() as db:
            result = await db.execute(select(McpServer).where(McpServer.name == name))
            return result.scalar_one_or_none()

    def _live_dir(self, name: str) -> Path:
        return self._settings.servers_dir / name

    def _new_dir(self, name: str) -> Path:
        return self._settings.servers_dir / f".{name}.new"

    def _previous_dir(self, name: str) -> Path:
        return self._settings.servers_dir / f".{name}.previous"

    def _swap_in(self, name: str) -> None:
        self._live_dir(name).rename(self._previous_dir(name))
        self._new_dir(name).rename(self._live_dir(name))

    def _restore(self, name: str) -> None:
        shutil.rmtree(self._live_dir(name), ignore_errors=True)
        self._previous_dir(name).rename(self._live_dir(name))

    def _write_state(self) -> None:
        temporary = self._state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._deployed, indent=2) + "\n")
        temporary.replace(self._state_file)
