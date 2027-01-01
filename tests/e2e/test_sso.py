"""E2E tests for signing in through an identity provider and managing who may."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hub.auth.admin import create_access_token
from hub.config import get_settings
from hub.models.log_entry import LogEntry
from hub.models.sso import SsoSettings, SsoUser
from tests.sso import (
    CLIENT_ID,
    CLIENT_SECRET,
    ISSUER,
    FakeProvider,
    Headers,
    add_rule,
    claims_of,
    come_back,
    connect,
    sign_in,
    visit_provider,
)

ME = "/api/v1/auth/me"


@pytest.fixture
def sso_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "sso_only", True)


@pytest.fixture
def sso_from_env(sso_only: None, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "sso_issuer_url": f"{ISSUER}/",
        "sso_client_id": CLIENT_ID,
        "sso_client_secret": CLIENT_SECRET,
        "sso_admin_groups": "hub-admins, owners",
    }.items():
        monkeypatch.setattr(get_settings(), name, value)


class TestSigningIn:
    async def test_a_group_member_gets_the_rules_role(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "staff", "viewer", everything="view")
        ana = await sign_in(client, provider, "ana", "staff")
        me = (await client.get(ME, headers=ana)).json()["data"]
        assert (me["username"], me["role"]) == ("ana", "viewer")
        # The hand-over cookie only works once.
        assert (await client.post("/api/v1/auth/sso/session")).status_code == 401

    async def test_strangers_are_refused_and_the_log_says_why(
        self,
        client: AsyncClient,
        auth_headers: Headers,
        provider: FakeProvider,
        db_session: AsyncSession,
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "staff", "admin")
        with pytest.raises(AssertionError, match="not_allowed"):
            await sign_in(client, provider, "eve", "guests")
        assert (await client.post("/api/v1/auth/sso/session")).status_code == 401
        assert (await db_session.scalars(select(SsoUser))).all() == []
        messages = (await db_session.scalars(select(LogEntry.message))).all()
        assert any("eve" in text and "Groups: guests" in text for text in messages)

    async def test_email_rules_need_a_verified_or_trusted_address(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "Ana@Example.com", "admin")
        with pytest.raises(AssertionError, match="not_allowed"):
            await sign_in(client, provider, "ana")
        await sign_in(client, provider, "ana", email_verified=True)
        await client.patch("/api/v1/sso", headers=auth_headers, json={"trust_email": True})
        await sign_in(client, provider, "ana")

    async def test_the_answer_must_belong_to_this_browser(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        assert "expired" in await come_back(client, code="good-code", state="made-up")
        await visit_provider(client, provider)
        assert "expired" in await come_back(client, code="good-code", state="made-up")
        await visit_provider(client, provider)
        client.cookies.clear()
        state = provider.query["state"]
        assert "expired" in await come_back(client, code="good-code", state=state)

    async def test_provider_errors_end_on_the_login_page(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await visit_provider(client, provider)
        answer = {"error": "access_denied", "state": provider.query["state"]}
        assert await come_back(client, **answer) == "/login?sso_error=denied"
        await visit_provider(client, provider)
        answer = {"code": "bad-code", "state": provider.query["state"]}
        assert await come_back(client, **answer) == "/login?sso_error=failed"
        provider.issuer = "https://evil.test"
        resp = await client.get("/api/v1/auth/sso/login")
        assert resp.headers["location"] == "/login?sso_error=unavailable"

    async def test_unavailable_until_configured(self, client: AsyncClient) -> None:
        resp = await client.get("/api/v1/auth/sso/login")
        assert resp.headers["location"] == "/login?sso_error=unavailable"
        options = (await client.get("/api/v1/auth/options")).json()["data"]
        assert options == {"password_login": True, "sso_name": None, "problem": None}

    async def test_cookies_are_protected(
        self,
        client: AsyncClient,
        auth_headers: Headers,
        provider: FakeProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(get_settings(), "service_url", "https://hub.test")
        await connect(client, auth_headers)
        resp = await client.get("/api/v1/auth/sso/login")
        cookie = resp.headers["set-cookie"].lower()
        assert all(flag in cookie for flag in ("httponly", "secure", "samesite=lax"))
        assert "hub.test%2Fapi%2Fv1%2Fauth%2Fsso%2Fcallback" in resp.headers["location"]


class TestChangesApplyToOpenSessions:
    async def test_rule_changes_and_blocks(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        rule = await add_rule(client, auth_headers, "staff", "admin")
        ana = await sign_in(client, provider, "ana", "staff")
        user_id = (await client.get(ME, headers=ana)).json()["data"]["user_id"]

        change = {"kind": "group", "value": "staff", "role": "viewer", "everything": "view"}
        await client.put(f"/api/v1/sso/rules/{rule}", headers=auth_headers, json=change)
        assert (await client.get(ME, headers=ana)).json()["data"]["role"] == "viewer"

        user = f"/api/v1/sso/users/{user_id}"
        await client.patch(user, headers=auth_headers, json={"blocked": True})
        assert (await client.get(ME, headers=ana)).status_code == 401
        with pytest.raises(AssertionError, match="not_allowed"):
            await sign_in(client, provider, "ana", "staff")
        await client.patch(user, headers=auth_headers, json={"blocked": False})
        assert (await client.get(ME, headers=ana)).status_code == 200

        await client.delete(f"/api/v1/sso/rules/{rule}", headers=auth_headers)
        assert (await client.get(ME, headers=ana)).status_code == 401
        listed = (await client.get("/api/v1/sso/users", headers=auth_headers)).json()
        assert listed["meta"]["total"] == 1
        assert listed["data"][0]["role"] is None

    async def test_turning_sso_off_or_changing_provider_ends_sessions(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "staff", "admin")
        ana = await sign_in(client, provider, "ana", "staff")
        for change in ({"enabled": False}, {"enabled": True, "issuer_url": "https://new.test"}):
            await client.patch("/api/v1/sso", headers=auth_headers, json=change)
            assert (await client.get(ME, headers=ana)).status_code == 401

    async def test_a_deleted_users_session_does_not_pass_to_the_next_user(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "staff", "admin")
        ana = await sign_in(client, provider, "ana", "staff")
        user_id = claims_of(ana)["sso_user_id"]
        resp = await client.delete(f"/api/v1/sso/users/{user_id}", headers=auth_headers)
        assert resp.status_code == 204
        bob = await sign_in(client, provider, "bob", "staff")
        assert claims_of(bob)["sso_user_id"] == user_id  # SQLite reuses the number
        assert (await client.get(ME, headers=ana)).status_code == 401

    async def test_admins_cannot_lock_themselves_out(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        await connect(client, auth_headers)
        await add_rule(client, auth_headers, "staff", "admin")
        ana = await sign_in(client, provider, "ana", "staff")
        user = f"/api/v1/sso/users/{claims_of(ana)['sso_user_id']}"
        assert (await client.patch(user, headers=ana, json={"blocked": True})).status_code == 409
        assert (await client.delete(user, headers=ana)).status_code == 409


class TestSsoOnly:
    @pytest.mark.usefixtures("sso_only")
    async def test_passwords_and_password_sessions_stop_working(self, client: AsyncClient) -> None:
        form = {"username": "admin", "password": "testpassword"}
        assert (await client.post("/api/v1/auth/token", data=form)).status_code == 403
        session = {"Authorization": f"Bearer {create_access_token('admin')}"}
        assert (await client.get("/api/v1/servers", headers=session)).status_code == 401
        stream = f"/api/v1/logs/stream?token={create_access_token('admin')}"
        assert (await client.get(stream)).status_code == 401
        options = (await client.get("/api/v1/auth/options")).json()["data"]
        assert options["password_login"] is False
        assert "missing" in options["problem"]

    @pytest.mark.usefixtures("sso_from_env")
    async def test_a_mistyped_address_is_reported_instead_of_crashing(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "sso_issuer_url", "auth.test")
        resp = await client.get("/api/v1/auth/options")
        assert "valid issuer address" in resp.json()["data"]["problem"]
        resp = await client.get("/api/v1/auth/sso/login")
        assert resp.headers["location"] == "/login?sso_error=unavailable"

    @pytest.mark.usefixtures("sso_from_env")
    async def test_works_from_the_environment_alone(
        self, client: AsyncClient, provider: FakeProvider
    ) -> None:
        options = (await client.get("/api/v1/auth/options")).json()["data"]
        assert options == {"password_login": False, "sso_name": "Authentik", "problem": None}
        ana = await sign_in(client, provider, "ana", "owners")
        settings = (await client.get("/api/v1/sso", headers=ana)).json()["data"]
        assert settings["enabled"] is True
        assert settings["admin_groups"] == ["hub-admins", "owners"]
        assert sorted(settings["locked"]) == ["client_id", "client_secret", "enabled", "issuer_url"]
        resp = await client.patch("/api/v1/sso", headers=ana, json={"enabled": False})
        assert resp.status_code == 422
        resp = await client.patch("/api/v1/sso", headers=ana, json={"display_name": "Home"})
        assert resp.status_code == 200

    async def test_the_last_admin_rule_cannot_go(
        self,
        client: AsyncClient,
        auth_headers: Headers,
        provider: FakeProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await connect(client, auth_headers)
        rule = await add_rule(client, auth_headers, "staff", "admin")
        ana = await sign_in(client, provider, "ana", "staff")
        monkeypatch.setattr(get_settings(), "sso_only", True)
        url = f"/api/v1/sso/rules/{rule}"
        assert (await client.delete(url, headers=ana)).status_code == 409
        change = {"kind": "group", "value": "staff", "role": "viewer", "everything": "view"}
        assert (await client.put(url, headers=ana, json=change)).status_code == 409
        assert (await client.get(ME, headers=ana)).json()["data"]["role"] == "admin"


class TestSettings:
    async def test_the_secret_is_encrypted_and_never_returned(
        self,
        client: AsyncClient,
        auth_headers: Headers,
        provider: FakeProvider,
        db_session: AsyncSession,
    ) -> None:
        await connect(client, auth_headers)
        resp = await client.get("/api/v1/sso", headers=auth_headers)
        assert CLIENT_SECRET not in resp.text
        data = resp.json()["data"]
        assert data["client_secret_set"] is True
        assert data["redirect_uri"] == "http://test/api/v1/auth/sso/callback"
        saved = await db_session.get(SsoSettings, 1)
        assert saved is not None
        assert saved.client_secret
        assert CLIENT_SECRET not in saved.client_secret

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ({"enabled": True}, 409),
            ({"issuer_url": "auth.test"}, 422),
            ({"scopes": "profile"}, 422),
            ({"groups_claim": " "}, 422),
        ],
    )
    async def test_rejects_unusable_settings(
        self, client: AsyncClient, auth_headers: Headers, change: dict[str, object], code: int
    ) -> None:
        resp = await client.patch("/api/v1/sso", headers=auth_headers, json=change)
        assert resp.status_code == code
        saved = (await client.get("/api/v1/sso", headers=auth_headers)).json()["data"]
        assert saved["enabled"] is False

    async def test_check_reports_each_step(
        self, client: AsyncClient, auth_headers: Headers, provider: FakeProvider
    ) -> None:
        async def check() -> dict[str, str]:
            resp = await client.post("/api/v1/sso/check", headers=auth_headers)
            return {item["name"]: item["status"] for item in resp.json()["data"]}

        assert await check() == {"Settings": "error"}
        await connect(client, auth_headers)
        provider.query = {"redirect_uri": "", "code_challenge": ""}
        assert await check() == {
            "Hub address": "warning",
            "Provider": "ok",
            "Signing keys": "ok",
            "Client ID and secret": "ok",
            "Access rules": "warning",
        }
        await client.patch("/api/v1/sso", headers=auth_headers, json={"client_secret": "wrong"})
        assert (await check())["Client ID and secret"] == "error"
        await client.patch(
            "/api/v1/sso", headers=auth_headers, json={"issuer_url": "https://other.test"}
        )
        assert (await check())["Provider"] == "error"

    async def test_rules_reject_duplicates_and_unknown_targets(
        self, client: AsyncClient, auth_headers: Headers
    ) -> None:
        await add_rule(client, auth_headers, "staff", "admin")
        rule = {"kind": "group", "value": "staff", "role": "admin"}
        resp = await client.post("/api/v1/sso/rules", headers=auth_headers, json=rule)
        assert resp.status_code == 409
        unknown = [{"id": 99, "level": "view"}]
        rule = {"kind": "group", "value": "new", "role": "user", "servers": unknown}
        resp = await client.post("/api/v1/sso/rules", headers=auth_headers, json=rule)
        assert resp.status_code == 404
        rules = (await client.get("/api/v1/sso/rules", headers=auth_headers)).json()["data"]
        assert [item["value"] for item in rules] == ["staff"]

    async def test_unknown_ids_are_not_found(
        self, client: AsyncClient, auth_headers: Headers
    ) -> None:
        for url in ("/api/v1/sso/rules/9", "/api/v1/sso/users/9"):
            assert (await client.delete(url, headers=auth_headers)).status_code == 404
