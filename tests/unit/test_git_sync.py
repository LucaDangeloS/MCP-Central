"""Updating MCP servers from Forgejo."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from hub import git_sync
from hub.config import Settings
from hub.git_sync import GitSync
from hub.models.server import McpServer
from tests.conftest import _TestSession

NAME = "demo-mcp"
MANIFEST: dict[str, Any] = {
    "name": NAME,
    "version": "2",
    "description": "new",
    "entrypoint": "main.py",
    "env": {"OLD": {}, "ADDED": {}},
}


def archive(code: str = "good", manifest: dict[str, Any] | None = None, extra: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr(f"{NAME}/manifest.json", json.dumps(manifest or MANIFEST))
        output.writestr(f"{NAME}/requirements.txt", "")
        output.writestr(f"{NAME}/main.py", code)
        if extra:
            output.writestr(extra, "x")
    return buffer.getvalue()


class FakeManager:
    """Starts whatever is on disk; code reading 'bad' fails to start, 'dies' exits early."""

    def __init__(self, servers_dir: Path) -> None:
        self.main = servers_dir / NAME / "main.py"
        self.running: str | None = "old"
        self.starts: list[str] = []

    async def stop_server(self, _name: str) -> None:
        self.running = None

    async def start_server(self, _name: str) -> None:
        code = self.main.read_text()
        self.starts.append(code)
        if code == "bad":
            raise RuntimeError("install failed")
        self.running = None if code == "dies" else code

    def get_process(self, _name: str) -> SimpleNamespace:
        return SimpleNamespace(is_running=self.running is not None)


class Setup:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.settings = Settings(
            data_dir=root / "data",
            servers_dir=root / "servers",
            git_sync_servers=NAME,
            git_sync_url="https://git.test",
            git_sync_owner="me",
            git_sync_token="read-token",
        )
        self.live = self.settings.servers_dir / NAME
        self.live.mkdir(parents=True)
        self.settings.data_dir.mkdir()
        (self.live / "main.py").write_text("old")
        (self.live / ".venv").mkdir()
        self.manager = FakeManager(self.settings.servers_dir)
        self.commit = "a" * 40
        self.content = archive()
        self.requests: list[httpx.Request] = []
        self.logs: list[tuple[str, str]] = []

        async def record(level: str, message: str, _raw: str | None = None) -> None:
            self.logs.append((level, message))

        monkeypatch.setattr(git_sync, "write_hub_log", record)
        self.sync = self.new_sync()

    def new_sync(self) -> GitSync:
        return GitSync(
            self.settings,
            self.manager,  # type: ignore[arg-type]
            _TestSession,
            httpx.MockTransport(self.respond),
            settle_seconds=0,
        )

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == f"/api/v1/repos/me/{NAME}/branches/main":
            return httpx.Response(200, json={"commit": {"id": self.commit}})
        if request.url.path == f"/api/v1/repos/me/{NAME}/archive/{self.commit}.zip":
            return httpx.Response(200, content=self.content)
        return httpx.Response(404)

    def leftovers(self) -> list[str]:
        return [path.name for path in self.settings.servers_dir.iterdir() if path.name != NAME]


async def add_server(**values: Any) -> None:
    async with _TestSession() as db:
        defaults: dict[str, Any] = {
            "name": NAME,
            "path": NAME,
            "status": "running",
            "env_vars": json.dumps({"OLD": "kept"}),
        }
        db.add(McpServer(**{**defaults, **values}))
        await db.commit()


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    return Setup(tmp_path, monkeypatch)


async def test_installs_new_commit_once_and_keeps_settings(setup: Setup) -> None:
    await add_server()
    await setup.sync.check_all()
    await setup.sync.check_all()

    assert setup.manager.starts == ["good"]
    assert setup.leftovers() == []
    assert not (setup.live / ".venv").exists()  # dependencies are reinstalled
    assert setup.requests[0].headers["Authorization"] == "token read-token"
    async with _TestSession() as db:
        server = (await db.execute(select(McpServer))).scalar_one()
    assert json.loads(server.env_vars) == {"OLD": "kept"}
    assert server.description == "new"

    restarted = setup.new_sync()
    await restarted.prepare()
    await restarted.check_all()
    assert setup.manager.starts == ["good"]


@pytest.mark.parametrize("code", ["bad", "dies"])
async def test_failed_start_restores_previous_code(setup: Setup, code: str) -> None:
    await add_server()
    setup.content = archive(code)
    await setup.sync.check_all()
    await setup.sync.check_all()

    assert setup.manager.starts == [code, "old"]  # not retried
    assert setup.manager.running == "old"
    assert (setup.live / ".venv").exists()
    assert setup.leftovers() == []
    assert [level for level, _ in setup.logs] == ["error"]

    setup.commit, setup.content = "b" * 40, archive()
    await setup.sync.check_all()
    assert setup.manager.running == "good"


@pytest.mark.parametrize(
    "content",
    [
        archive(manifest={**MANIFEST, "name": "other-mcp"}),
        archive(manifest={**MANIFEST, "module": "other"}),
        archive(manifest={**MANIFEST, "entrypoint": "missing.py"}),
        archive(extra=f"{NAME}/../../escape.py"),
        b"not a zip",
    ],
)
async def test_invalid_code_never_stops_the_server(setup: Setup, content: bytes) -> None:
    await add_server()
    setup.content = content
    await setup.sync.check_all()

    assert setup.manager.running == "old"
    assert setup.manager.starts == []
    assert setup.leftovers() == []
    assert setup.logs[0][0] == "error"


async def test_stopped_server_is_left_alone(setup: Setup) -> None:
    await add_server(status="stopped")
    await setup.sync.check_all()
    assert len(setup.requests) == 1
    assert setup.manager.starts == []


async def test_unreachable_repository_is_reported_and_retried(setup: Setup) -> None:
    await add_server()
    setup.settings.git_sync_owner = "nobody"
    await setup.sync.check_all()
    assert setup.logs[0][0] == "error"
    setup.settings.git_sync_owner = "me"
    await setup.sync.check_all()
    assert setup.manager.running == "good"


async def test_interrupted_update_is_undone_at_startup(setup: Setup) -> None:
    previous = setup.settings.servers_dir / f".{NAME}.previous"
    setup.live.rename(previous)
    setup.live.mkdir()
    (setup.live / "main.py").write_text("half installed")
    await setup.sync.prepare()
    assert (setup.live / "main.py").read_text() == "old"
    assert not previous.exists()


def test_server_names_cannot_be_paths() -> None:
    with pytest.raises(ValidationError):
        Settings(git_sync_servers="../data")
