"""Repository addresses: checking them and finding them in deployed files."""

from __future__ import annotations

import configparser
import re
from pathlib import Path

_WEB_URL = re.compile(r"(https?)://(?:[^/@\s]*@)?([\w.-]+(?::\d+)?)/([\w./-]+)")
_SSH_URL = re.compile(r"(?:ssh://)?(?:[\w.-]+@)([\w.-]+)(?::\d+/|[:/])([\w./-]+)")


def normalize_git_url(value: str) -> str:
    """Return the web address of a repository, without login details or a .git ending."""
    value = value.strip()
    if web := _WEB_URL.fullmatch(value):
        scheme, host, path = web.groups()
    elif ssh := _SSH_URL.fullmatch(value):
        scheme, (host, path) = "https", ssh.groups()
    else:
        scheme, host, path = "", "", ""
    parts = path.strip("/").removesuffix(".git").split("/")
    if len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        raise ValueError("Use an address like https://git.example.com/owner/repository")
    return f"{scheme}://{host}/{'/'.join(parts)}"


def detect_git_url(server_dir: Path) -> str | None:
    """Read the address of the origin remote when the deployed files include a .git folder."""
    parser = configparser.ConfigParser(strict=False, allow_no_value=True, interpolation=None)
    try:
        parser.read(server_dir / ".git" / "config", encoding="utf-8")
        return normalize_git_url(parser.get('remote "origin"', "url", fallback="") or "")
    except (configparser.Error, OSError, ValueError):
        return None
