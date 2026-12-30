"""OpenID Connect authorization code flow with PKCE."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, urlencode, urlsplit

from httpx import AsyncClient, HTTPError, InvalidURL, Response
from jose import jwt
from jose.exceptions import JOSEError

from hub.auth.sso import SsoConfig

# Asymmetric only: a token signed with the client secret proves nothing about the provider's key.
_ALGORITHMS = frozenset(
    ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512")
)


class OidcError(Exception):
    """The provider could not be reached or its answer cannot be trusted."""


@dataclass(frozen=True)
class Provider:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str | None
    accepts_secret_in_body: bool


@dataclass(frozen=True)
class LoginAttempt:
    """Values that tie the provider's answer to the browser that asked."""

    state: str
    nonce: str
    verifier: str
    redirect_uri: str

    @classmethod
    def start(cls, redirect_uri: str) -> LoginAttempt:
        return cls(
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(48),
            redirect_uri,
        )


def http_client() -> AsyncClient:
    return AsyncClient(timeout=10)


# JSON documents from the provider have no fixed shape, hence Any.
def _json_object(response: Response, what: str) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError as exc:
        raise OidcError(f"{what} is not JSON (HTTP {response.status_code})") from exc
    if not isinstance(body, dict):
        raise OidcError(f"{what} is not a JSON object")
    return body


async def _get(url: str, what: str, token: str | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with http_client() as http:
            response = await http.get(url, headers=headers)
    except (HTTPError, InvalidURL) as exc:
        raise OidcError(f"Could not load {what} from {url}: {exc!r}") from exc
    if response.status_code != 200:
        raise OidcError(f"{what} at {url} answered HTTP {response.status_code}")
    return _json_object(response, what)


async def discover(issuer_url: str) -> Provider:
    document = await _get(
        f"{issuer_url}/.well-known/openid-configuration", "The discovery document"
    )
    issuer = document.get("issuer")
    if not isinstance(issuer, str) or issuer.rstrip("/") != issuer_url:
        raise OidcError(f"The provider calls itself {issuer!r}, not {issuer_url!r}")

    def endpoint(name: str) -> str:
        url = document.get(name)
        if not isinstance(url, str) or urlsplit(url).scheme not in ("http", "https"):
            raise OidcError(f"The discovery document has no valid {name}")
        return url

    methods = document.get("token_endpoint_auth_methods_supported") or []
    return Provider(
        issuer=issuer,
        authorization_endpoint=endpoint("authorization_endpoint"),
        token_endpoint=endpoint("token_endpoint"),
        jwks_uri=endpoint("jwks_uri"),
        userinfo_endpoint=(
            endpoint("userinfo_endpoint") if document.get("userinfo_endpoint") else None
        ),
        accepts_secret_in_body="client_secret_post" in methods,
    )


async def load_signing_keys(provider: Provider) -> list[dict[str, Any]]:
    keys = (await _get(provider.jwks_uri, "The signing keys")).get("keys")
    usable = [
        key
        for key in (keys if isinstance(keys, list) else [])
        if isinstance(key, dict) and key.get("kty") in ("RSA", "EC") and key.get("use") != "enc"
    ]
    if not usable:
        raise OidcError(
            "The provider publishes no signing key. In Authentik, select a Signing Key "
            "in the provider's settings."
        )
    return usable


def authorization_url(provider: Provider, config: SsoConfig, attempt: LoginAttempt) -> str:
    challenge = hashlib.sha256(attempt.verifier.encode()).digest()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": attempt.redirect_uri,
            "scope": config.scopes,
            "state": attempt.state,
            "nonce": attempt.nonce,
            "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
    )
    separator = "&" if urlsplit(provider.authorization_endpoint).query else "?"
    return f"{provider.authorization_endpoint}{separator}{query}"


async def _post_code(
    provider: Provider, config: SsoConfig, code: str, attempt: LoginAttempt
) -> Response:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": attempt.redirect_uri,
        "code_verifier": attempt.verifier,
    }
    auth: tuple[str, str] | None = None
    if provider.accepts_secret_in_body:
        form |= {"client_id": config.client_id, "client_secret": config.client_secret}
    else:
        auth = (quote_plus(config.client_id), quote_plus(config.client_secret))
    try:
        async with http_client() as http:
            if auth:
                return await http.post(provider.token_endpoint, data=form, auth=auth)
            return await http.post(provider.token_endpoint, data=form)
    except (HTTPError, InvalidURL) as exc:
        raise OidcError(f"Could not reach {provider.token_endpoint}: {exc!r}") from exc


async def check_credentials(
    provider: Provider, config: SsoConfig, redirect_uri: str
) -> bool | None:
    """Send a made-up code: a provider that accepts the client complains about the code instead.

    Returns None when the answer does not settle it.
    """
    response = await _post_code(
        provider, config, secrets.token_urlsafe(16), LoginAttempt.start(redirect_uri)
    )
    error = _json_object(response, "The token endpoint's answer").get("error")
    if error == "invalid_grant":
        return True
    return False if error in ("invalid_client", "unauthorized_client") else None


def _verify_id_token(
    id_token: str,
    access_token: str | None,
    keys: list[dict[str, Any]],
    provider: Provider,
    config: SsoConfig,
    nonce: str,
) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
        algorithm = header.get("alg")
        if algorithm not in _ALGORITHMS:
            raise OidcError(
                f"The ID token is signed with {algorithm}. In Authentik, select a Signing Key "
                "in the provider's settings."
            )
        kid, kty = header.get("kid"), "EC" if algorithm.startswith("ES") else "RSA"
        candidates = [
            key
            for key in keys
            if key["kty"] == kty and (kid is None or key.get("kid") in (None, kid))
        ]
        claims: dict[str, Any] = jwt.decode(
            id_token,
            {"keys": candidates},
            algorithms=[algorithm],
            audience=config.client_id,
            issuer=provider.issuer,
            access_token=access_token,
            options={
                "leeway": 60,
                "require_aud": True,
                "require_exp": True,
                "require_iss": True,
                "require_sub": True,
            },
        )
    except JOSEError as exc:
        raise OidcError(f"The ID token is not valid: {exc}") from exc
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise OidcError("The ID token belongs to a different sign-in attempt")
    if claims.get("azp", config.client_id) != config.client_id:
        raise OidcError("The ID token was issued to a different application")
    if not claims["sub"]:
        raise OidcError("The ID token does not say who signed in")
    return claims


async def fetch_claims(
    provider: Provider, config: SsoConfig, code: str, attempt: LoginAttempt
) -> dict[str, Any]:
    """Exchange the code and return the verified claims about the person signing in."""
    response = await _post_code(provider, config, code, attempt)
    body = _json_object(response, "The token endpoint's answer")
    if response.status_code != 200:
        raise OidcError(
            f"The provider refused the code: {body.get('error')} {body.get('error_description')}"
        )
    id_token, access_token = body.get("id_token"), body.get("access_token")
    if not isinstance(id_token, str):
        raise OidcError("The provider sent no ID token")
    access_token = access_token if isinstance(access_token, str) else None
    keys = await load_signing_keys(provider)
    claims = _verify_id_token(id_token, access_token, keys, provider, config, attempt.nonce)

    # Providers may leave groups or email out of the ID token and only return them here.
    wanted = (config.groups_claim, "email", "preferred_username")
    if provider.userinfo_endpoint and access_token and any(name not in claims for name in wanted):
        extra = await _get(provider.userinfo_endpoint, "The user info", access_token)
        if extra.get("sub") != claims["sub"]:
            raise OidcError("The user info describes a different person")
        # An email and its verified flag only mean something together.
        if "email" in claims:
            extra.pop("email", None)
            extra.pop("email_verified", None)
        else:
            claims.pop("email_verified", None)
        claims = {**extra, **claims}
    return claims
