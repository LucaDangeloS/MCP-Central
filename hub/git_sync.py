"""Keep deployed MCP servers up to date with their repositories on Forgejo or GitHub.

Each server with updates switched on follows its repository. A new commit is
installed in place of the running code, and the previous code comes back if it does not start.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import traceback
import zipfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
import structlog
from sqlalchemy import select, update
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
from hub.models.git_sync import GitSyncSettings, load_git_sync_settings
from hub.models.server import McpServer, ServerStatus
from hub.process.manager import ProcessManager
from hub.process.remote import decrypt_upstream_token

logger = structlog.get_logger(__name__)


class GitSync:
    """Checks for new commits and updates the MCP servers one at a time."""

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
        self._wake = asyncio.Event()
        # Commit and reason per server. Kept in memory only, so restarting the hub tries again.
        self._failed: dict[str, tuple[str, str]] = {}

    async def prepare(self) -> None:
        """Undo any update the last shutdown interrupted."""
        for previous in list(self._settings.servers_dir.glob(".*.previous")):
            name = previous.name[1 : -len(".previous")]
            await asyncio.to_thread(self._restore, name)
            logger.warning("git_sync_restored_interrupted_update", server_name=name)

    def wake(self) -> None:
        """Check again now, using the current settings."""
        self._wake.set()

    async def run(self) -> None:
        """Check for new commits until cancelled."""
        while True:
            self._wake.clear()
            minutes = 5
            try:
                async with self._session_factory() as db:
                    options = await load_git_sync_settings(db)
                minutes = options.interval_minutes
                if options.enabled:
                    await self.check_all(options)
            except Exception as exc:
                # The next check must still happen.
                logger.error("git_sync_failed", error=str(exc), traceback=traceback.format_exc())
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), minutes * 60)

    async def check_all(self, options: GitSyncSettings) -> None:
        async with self._session_factory() as db:
            result = await db.execute(
                select(McpServer).where(
                    McpServer.git_sync.is_(True), McpServer.source_type != "proxy"
                )
            )
            servers = result.scalars().all()
        async with httpx.AsyncClient(
            timeout=30, follow_redirects=True, transport=self._transport
        ) as client:
            for server in servers:
                error = None
                try:
                    await self._check(client, server, options)
                except Exception as exc:
                    # One unreachable repository must not stop the others.
                    error = str(exc) or type(exc).__name__
                    if error != server.git_error:
                        logger.error("git_sync_check_failed", server_name=server.name, error=error)
                        await write_hub_log(
                            "error",
                            f"git_sync {server.name}: check failed: {error}",
                            traceback.format_exc(),
                        )
                await self._save(server.name, git_checked_at=datetime.now(UTC), git_error=error)

    async def _check(
        self, client: httpx.AsyncClient, server: McpServer, options: GitSyncSettings
    ) -> None:
        name = server.name
        if server.path != name:
            raise ValueError(f"the server's folder is '{server.path}', not '{name}'")
        if not server.git_url and not options.repositories_url:
            raise ValueError("no repository address is set")
        url = server.git_url or f"{options.repositories_url}/{name}"
        root, owner, repository = url.rsplit("/", 2)
        on_github = root == "https://github.com"
        api = "https://api.github.com" if on_github else f"{root}/api/v1"
        api = f"{api}/repos/{owner}/{repository}"
        headers = {}
        # A server can point anywhere, so the token only goes to the host it was entered for.
        if options.token and root == options.repositories_url.rpartition("/")[0]:
            headers["Authorization"] = f"token {decrypt_upstream_token(options.token)}"

        response = await client.get(f"{api}/branches/{options.branch}", headers=headers)
        if response.status_code == httpx.codes.NOT_FOUND:
            raise ValueError(f"cannot read the '{options.branch}' branch of {url}")
        response.raise_for_status()
        latest = response.json()["commit"]
        commit = str(latest["sha" if on_github else "id"])
        message = str((latest["commit"] if on_github else latest).get("message", ""))
        if commit != server.git_latest_commit:
            await self._save(name, git_latest_commit=commit)
        if commit == server.git_commit:
            return
        failed_commit, reason = self._failed.get(name, ("", ""))
        if commit == failed_commit:
            raise RuntimeError(reason)
        if server.status == ServerStatus.stopped.value:
            return  # Stopped on purpose: update it once it is started again.

        archive_path = f"zipball/{commit}" if on_github else f"archive/{commit}.zip"
        archive = await client.get(f"{api}/{archive_path}", headers=headers)
        archive.raise_for_status()
        try:
            manifest = await asyncio.to_thread(self._unpack, name, archive.content)
            self._check_run_settings(server, manifest)
            await self._install(name)
        except Exception as exc:
            reason = f"commit {commit[:7]} was not installed: {exc}"
            self._failed[name] = (commit, reason)
            await asyncio.to_thread(shutil.rmtree, self._new_dir(name), True)
            raise RuntimeError(reason) from exc

        # Settings (env_vars) stay as they are: adding a new one as "" instead of leaving it
        # unset can crash a server the next time it starts.
        await self._save(
            name,
            description=str(manifest.get("description", "")),
            manifest_tools=json.dumps(_manifest_tools(manifest)),
            git_commit=commit,
            git_commit_message=message.partition("\n")[0],
        )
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
                # The archive holds everything inside one folder.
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

    async def _save(self, name: str, **values: Any) -> None:
        async with self._session_factory() as db:
            await db.execute(update(McpServer).where(McpServer.name == name).values(**values))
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
