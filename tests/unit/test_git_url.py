"""Repository address parsing and detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from hub.git_url import detect_git_url, normalize_git_url


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://git.test/me/tool.git", "https://git.test/me/tool"),
        (" http://git.test:3000/me/tool/ ", "http://git.test:3000/me/tool"),
        ("https://user:secret@git.test/me/tool", "https://git.test/me/tool"),
        ("git@github.com:me/tool.git", "https://github.com/me/tool"),
        ("ssh://git@git.test:2222/me/tool.git", "https://git.test/me/tool"),
    ],
)
def test_normalizes(value: str, expected: str) -> None:
    assert normalize_git_url(value) == expected


@pytest.mark.parametrize(
    "value", ["", "tool", "https://git.test/tool", "file:///etc/passwd", "https://git.test/../x"]
)
def test_rejects(value: str) -> None:
    with pytest.raises(ValueError, match="Use an address like"):
        normalize_git_url(value)


def test_detects_origin(tmp_path: Path) -> None:
    assert detect_git_url(tmp_path) is None
    (tmp_path / ".git").mkdir()
    config = tmp_path / ".git" / "config"
    config.write_text(
        '[core]\n\tbare = false\n[remote "fork"]\n\turl = https://git.test/other/x\n'
        '[remote "origin"]\n\turl = git@git.test:me/tool.git\n\tfetch = +refs/*:refs/*\n'
    )
    assert detect_git_url(tmp_path) == "https://git.test/me/tool"
    config.write_text("not a config")
    assert detect_git_url(tmp_path) is None
