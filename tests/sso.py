"""A pretend identity provider, and shortcuts to sign in through it."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient, MockTransport, Request, Response
from jose import jwk, jwt

from hub.auth import oidc

Headers = dict[str, str]

ISSUER = "https://auth.test/application/o/mcp"
CLIENT_ID = "mcp-central"
CLIENT_SECRET = "provider-secret"


def _make_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


KEY = _make_key()
OTHER_KEY = _make_key()


class FakeProvider:
    """Answers like Authentik. Change the attributes to misbehave."""

    def __init__(self) -> None:
        self.person: dict[str, Any] = {}
        self.claims: dict[str, Any] = {}  # overrides for the ID token
        self.userinfo: dict[str, Any] = {}
        self.issuer = f"{ISSUER}/"
        self.signing_key = KEY
        self.algorithm = "RS256"
        self.auth_methods = ["client_secret_post", "client_secret_basic"]
        self.query: dict[str, str] = {}
        self.token_requests: list[dict[str, str]] = []

    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": "https://auth.test/authorize",
            "token_endpoint": "https://auth.test/token",
            "userinfo_endpoint": "https://auth.test/userinfo",
            "jwks_uri": "https://auth.test/jwks",
            "token_endpoint_auth_methods_supported": self.auth_methods,
        }

    def id_token(self, access_token: str) -> str:
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "nonce": self.query.get("nonce"),
            **self.person,
            **self.claims,
        }
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(
            claims,
            self.signing_key,
            algorithm=self.algorithm,
            headers={"kid": "main"},
            access_token=None if "at_hash" in claims else access_token,
        )

    def _token(self, request: Request) -> Response:
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        self.token_requests.append(form)
        header = request.headers.get("authorization", "")
        if header.startswith("Basic "):
            client = base64.b64decode(header[6:]).decode().split(":")
        else:
            client = [form.get("client_id"), form.get("client_secret")]
        if client != [CLIENT_ID, CLIENT_SECRET]:
            return Response(400, json={"error": "invalid_client"})
        challenge = hashlib.sha256(form["code_verifier"].encode()).digest()
        if (
            form["code"] != "good-code"
            or form["redirect_uri"] != self.query["redirect_uri"]
            or base64.urlsafe_b64encode(challenge).rstrip(b"=").decode()
            != self.query["code_challenge"]
        ):
            return Response(400, json={"error": "invalid_grant"})
        token = "provider-token"
        return Response(200, json={"access_token": token, "id_token": self.id_token(token)})

    def handle(self, request: Request) -> Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return Response(200, json=self.discovery())
        if path == "/jwks":
            public = jwk.construct(KEY, "RS256").public_key().to_dict()
            return Response(200, json={"keys": [{**public, "kid": "main", "use": "sig"}]})
        if path == "/token":
            return self._token(request)
        if path == "/userinfo" and request.headers["authorization"] == "Bearer provider-token":
            return Response(200, json=self.userinfo or self.person)
        return Response(404)


@contextmanager
def running(provider: FakeProvider, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeProvider]:
    with monkeypatch.context() as patch:
        transport = MockTransport(provider.handle)
        patch.setattr(oidc, "http_client", lambda: AsyncClient(transport=transport))
        yield provider


async def connect(client: AsyncClient, admin: Headers) -> None:
    resp = await client.patch(
        "/api/v1/sso",
        headers=admin,
        json={
            "enabled": True,
            "issuer_url": ISSUER,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    assert resp.status_code == 200, resp.text


async def add_rule(client: AsyncClient, admin: Headers, value: str, role: str, **scope: Any) -> int:
    kind = "email" if "@" in value else "group"
    resp = await client.post(
        "/api/v1/sso/rules",
        headers=admin,
        json={"kind": kind, "value": value, "role": role, **scope},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["data"]["id"])


async def visit_provider(client: AsyncClient, provider: FakeProvider) -> None:
    """Follow the login button up to the provider's page."""
    resp = await client.get("/api/v1/auth/sso/login")
    url = urlsplit(resp.headers["location"])
    assert url.netloc == "auth.test", resp.headers["location"]
    provider.query = {name: values[0] for name, values in parse_qs(url.query).items()}


async def come_back(client: AsyncClient, **query: str) -> str:
    resp = await client.get("/api/v1/auth/sso/callback", params=query)
    assert resp.status_code == 303
    return resp.headers["location"]


async def sign_in(
    client: AsyncClient, provider: FakeProvider, name: str = "ana", *groups: str, **claims: Any
) -> Headers:
    provider.person = {
        "sub": f"id-of-{name}",
        "preferred_username": name,
        "email": f"{name}@example.com",
        "email_verified": False,
        "groups": list(groups),
        **claims,
    }
    await visit_provider(client, provider)
    location = await come_back(client, code="good-code", state=provider.query["state"])
    assert location == "/login?sso=done", location
    resp = await client.post("/api/v1/auth/sso/session")
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def claims_of(headers: Headers) -> dict[str, Any]:
    payload = headers["Authorization"].split(".")[1]
    data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(payload + "=="))
    return data
