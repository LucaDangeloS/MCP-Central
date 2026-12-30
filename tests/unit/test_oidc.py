"""Unit tests for the checks on what the identity provider sends."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

from hub.auth import oidc
from hub.auth.sso import SsoConfig
from tests.sso import CLIENT_ID, CLIENT_SECRET, ISSUER, OTHER_KEY, FakeProvider

CONFIG = SsoConfig(
    enabled=True,
    display_name="Authentik",
    issuer_url=ISSUER,
    client_id=CLIENT_ID,
    client_secret=CLIENT_SECRET,
    scopes="openid profile email",
    groups_claim="groups",
    trust_email=False,
    admin_groups=(),
    locked=(),
)
REDIRECT = "https://hub.test/callback"


async def exchange(provider: FakeProvider, config: SsoConfig = CONFIG) -> dict[str, Any]:
    found = await oidc.discover(config.issuer_url)
    attempt = oidc.LoginAttempt.start(REDIRECT)
    url = oidc.authorization_url(found, config, attempt)
    provider.query = dict(parse_qsl(urlsplit(url).query))
    provider.person = provider.person or {
        "sub": "1",
        "email": "ana@example.com",
        "preferred_username": "ana",
        "groups": ["staff"],
    }
    return await oidc.fetch_claims(found, config, "good-code", attempt)


@pytest.mark.parametrize("methods", [["client_secret_post"], ["client_secret_basic"], None])
async def test_returns_verified_claims(provider: FakeProvider, methods: list[str] | None) -> None:
    provider.auth_methods = methods  # type: ignore[assignment]
    claims = await exchange(provider)
    assert (claims["sub"], claims["groups"]) == ("1", ["staff"])


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-app"},
        {"aud": None},
        {"iss": "https://evil.test/"},
        {"iss": None},
        {"exp": int(time.time()) - 3600},
        {"exp": None},
        {"nonce": "replayed"},
        {"nonce": None},
        {"azp": "another-app"},
        {"sub": None},
        {"sub": ""},
        {"at_hash": "wrong"},
    ],
)
async def test_rejects_bad_id_tokens(provider: FakeProvider, claims: dict[str, Any]) -> None:
    provider.claims = claims
    with pytest.raises(oidc.OidcError):
        await exchange(provider)


async def test_rejects_a_token_signed_with_another_key(provider: FakeProvider) -> None:
    provider.signing_key = OTHER_KEY
    with pytest.raises(oidc.OidcError, match="Signature verification failed"):
        await exchange(provider)


async def test_rejects_a_token_signed_with_the_client_secret(provider: FakeProvider) -> None:
    provider.signing_key, provider.algorithm = CLIENT_SECRET, "HS256"
    with pytest.raises(oidc.OidcError, match="select a Signing Key"):
        await exchange(provider)


async def test_reads_groups_from_user_info(provider: FakeProvider) -> None:
    provider.person = {"sub": "1"}
    provider.userinfo = {"sub": "1", "groups": ["staff"], "aud": "ignored"}
    claims = await exchange(provider)
    assert claims["groups"] == ["staff"]
    assert claims["aud"] == CLIENT_ID


async def test_user_info_cannot_verify_a_different_email(provider: FakeProvider) -> None:
    provider.person = {"sub": "1", "email": "boss@example.com", "email_verified": False}
    provider.userinfo = {"sub": "1", "email": "me@example.com", "email_verified": True}
    claims = await exchange(provider)
    assert (claims["email"], claims["email_verified"]) == ("boss@example.com", False)


async def test_rejects_user_info_about_someone_else(provider: FakeProvider) -> None:
    provider.person = {"sub": "1"}
    provider.userinfo = {"sub": "2", "groups": ["admins"]}
    with pytest.raises(oidc.OidcError, match="different person"):
        await exchange(provider)


async def test_discovery_must_name_the_configured_issuer(provider: FakeProvider) -> None:
    provider.issuer = "https://auth.test/"
    with pytest.raises(oidc.OidcError, match="calls itself"):
        await oidc.discover(ISSUER)


async def test_checks_credentials_without_signing_in(provider: FakeProvider) -> None:
    found = await oidc.discover(ISSUER)
    provider.query = {"redirect_uri": REDIRECT, "code_challenge": ""}
    assert await oidc.check_credentials(found, CONFIG, REDIRECT) is True
    wrong = replace(CONFIG, client_secret="wrong")
    assert await oidc.check_credentials(found, wrong, REDIRECT) is False
