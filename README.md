# MCP Central

MCP Central is a self-hosted hub for deploying, managing, and proxying MCP servers from one web UI and one unified MCP endpoint.

## Features

- FastAPI backend with JWT admin login and API key authentication.
- Single sign-on through OpenID Connect (such as Authentik), with roles limited to chosen groups and servers.
- React/Vite admin UI for dashboard, servers, groups, API keys, logs, uploads, and endpoints.
- ZIP-based MCP server deployment using a `manifest.json` package format.
- Single-file Python MCP server creation from the browser.
- Per-server lifecycle controls: start, stop, and restart.
- Runtime environment variables per server, injected on next start or restart.
- SQLite persistence for configuration and logs.
- Docker Compose deployment with persistent `data/` and `servers/` volumes.
- Unified MCP endpoints for managed stdio servers and remote MCP proxies.
- API keys show the last time they were used on an MCP endpoint.

## Remote MCP proxies

Open **New → Remote Proxy** and enter the upstream URL. Choose Streamable HTTP or legacy
HTTP + SSE and add a bearer token if required. Starting the proxy discovers and lists the
upstream tools under **Servers**. MCP Central opens an upstream session for each tool call.

An admin can change the URL, transport, token and token header later with the settings button of the
server; restart it afterwards. The token is sent as `Authorization: Bearer <token>`. With another
header, such as `X-API-Key`, the token is sent alone. A saved token is never shown again, and moving
the server to another host requires entering it again.

Use package deployment for local stdio servers.

Proxies require a hub API key by default. Assign a server key or use a key from an
authenticated group that contains the server.
Set a tool-call limit to cap the combined calls to that proxy across MCP endpoints.
Limits reset on process restart and are enforced in one-minute windows.
**Logs** records each call's tool, outcome and duration, never its response. The upstream bearer token is
encrypted using the hub's `SECRET_KEY`, so changing that key requires re-entering the token.

## API keys

A server or group needs an API key when **Require API key** is on in its settings, or as soon as a key
is created for it. When its last key is deleted, the setting from before applies again, so it becomes
public if the setting was off. A server also needs a key while one of its groups does.

Whatever needs a key is marked **API key required** in the UI. It is left out of
`/.well-known/mcp-central.json` and the tools of `/mcp`, unless the request carries a key that opens it
(`Authorization: Bearer`, followed by the key).

## Quick Start

1. Copy the example environment file:

```bash
cp .env.example .env
```

2. Edit `.env` and set at least these required values:

```env
SECRET_KEY=replace_with_a_long_random_value
ADMIN_PASSWORD=replace_with_a_strong_password
```

You can generate a secret key with:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

3. Build and start the application:

```bash
docker compose build
docker compose up -d
```

4. Open the UI:

```text
http://localhost:8000
```

If you set `HUB_PORT` in `.env`, use that port instead.
Set `SERVICE_URL` when MCP Central is exposed through a reverse proxy, tunnel, or custom domain;
the UI endpoint page and public discovery examples will use that URL.

5. Check health:

```bash
curl -f http://localhost:8000/api/health
```

## Docker Compose Options

Configuration is controlled through `.env`; there is only one `docker-compose.yml`.

| Variable | Default | Description |
| --- | --- | --- |
| `SECRET_KEY` | required | Secret used to sign admin JWT tokens. |
| `ADMIN_USERNAME` | `admin` | Admin login username. |
| `ADMIN_PASSWORD` | required | Admin login password. |
| `SSO_ONLY` | `false` | Turns off the admin password; single sign-on is the only way in. |
| `SSO_ISSUER_URL`, `SSO_CLIENT_ID`, `SSO_CLIENT_SECRET` | Settings page | Single sign-on connection. Take precedence over the Settings page. |
| `SSO_ADMIN_GROUPS` | empty | Comma-separated provider groups whose members are always admins. |
| `HUB_PORT` | `8000` | Host port mapped to the hub container's internal port `8000`. |
| `SERVICE_URL` | request URL | Canonical externally reachable URL used in generated endpoints and examples. |
| `DEBUG` | `false` | Enables debug logging. |
| `TZ` | `Europe/Madrid` | Container timezone. |
| `PROXY_PORT` | `8888` | Internal tinyproxy port used for MCP server egress. |
| `BLOCKED_IP_RANGES` | private/link-local ranges | CIDR ranges documented for network filtering. |
| `BLOCKED_DOMAINS` | metadata domains | Domains blocked by tinyproxy filtering. |
| `SERVER_MAX_MEMORY_MB` | `512` | Memory limit per managed MCP server process. |
| `SERVER_RESTART_MAX_RETRIES` | `5` | Maximum automatic restart attempts. |
| `SERVER_RESTART_BACKOFF_SECONDS` | `5` | Initial restart backoff in seconds. |
| `SERVER_START_CONCURRENCY` | `4` | Maximum MCP server processes to start concurrently. |
| `SERVER_REQUEST_TIMEOUT_SECONDS` | `30` | Timeout for one JSON-RPC request forwarded to a managed server. |
| `SERVER_HEALTH_CHECK_INTERVAL` | `30` | Health check interval for managed servers. |
| `HUB_MEMORY_LIMIT` | `2g` | Docker resource memory limit for the hub service. |
| `HUB_CPU_LIMIT` | `2.0` | Docker resource CPU limit for the hub service. |

The Compose service is named `hub`, the container is named `mcp-central`, and the container always listens internally on port `8000`.

## Single Sign-On

Connect an OpenID Connect provider on the **Settings** page, choose who may sign in and what they can
see or edit, and optionally turn off the admin password with `SSO_ONLY=true`. See
[docs/single-sign-on.md](docs/single-sign-on.md) for the Authentik setup, the roles and recovery.

## Updating Servers From Git

MCP Central can keep servers up to date with their Forgejo repositories. On the **Settings** page,
enter the address of your repositories (such as `https://git.example.com/owner`) and a token with
read-only repository access. The token is stored encrypted. The same page sets how often to check,
whether new servers are updated by default, and a switch that pauses all updates.

Then turn on **Update from Git** in a server's own settings. It follows the repository with the same
name unless you enter a different address there. Uploaded files that include a `.git` folder can fill
in the address for you. The token is only sent to the host set in Settings, so repositories elsewhere,
such as on GitHub, must be public. The server's details show the installed commit, the last check and
any problem.

When there is a new commit, the hub installs it and restarts that server. If the new version does
not start, the previous one is put back; that commit is not tried again until the hub restarts. Good
to know:

- The server must already be deployed. Its settings, groups and API keys are kept.
- The first check replaces the deployed files with the repository, so commit any local changes first.
- A stopped server is not updated until you start it.
- A commit that changes how the server is launched is refused; upload that version by hand.

## Volumes

Docker Compose mounts two local runtime directories:

- `./data:/app/data` stores the SQLite database and logs.
- `./servers:/app/servers` stores deployed MCP server packages.

These directories are intentionally git-ignored except for `.gitkeep` placeholders.

## Development

Backend dependencies are managed with `uv`:

```bash
uv run pytest tests/ -v
uv run ruff check hub/
uv run mypy hub/
```

Frontend dependencies are managed with `pnpm` from `frontend/`:

```bash
pnpm install
pnpm test
pnpm build
```

Do not commit `.env`, database files, deployed server packages, virtual environments, `node_modules`, caches, or build artifacts.

## License

MCP Central is licensed under the MIT License. See [LICENSE](LICENSE) for details.
