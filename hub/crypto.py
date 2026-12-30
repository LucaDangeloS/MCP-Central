"""Encryption of values the hub has to read back, keyed by SECRET_KEY."""

from __future__ import annotations

import hashlib
from base64 import urlsafe_b64encode

from cryptography.fernet import Fernet

from hub.config import get_settings


def _cipher(purpose: str) -> Fernet:
    key = f"mcp-central {purpose}:{get_settings().secret_key}".encode()
    return Fernet(urlsafe_b64encode(hashlib.sha256(key).digest()))


def encrypt(value: str, purpose: str) -> str:
    return _cipher(purpose).encrypt(value.encode()).decode()


def decrypt(value: str, purpose: str, max_age: int | None = None) -> str:
    """Raise ``cryptography.fernet.InvalidToken`` if altered, too old or made for another use."""
    return _cipher(purpose).decrypt(value.encode(), ttl=max_age).decode()
