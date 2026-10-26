"""Tfinal3: a benchmark commit is reported only for this checkout."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from silicon_csi.evaluation.benchmark import _git_commit

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=cwd,
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()


def _commit_repository(root: Path) -> str:
    _git(root, "init")
    _git(root, "config", "user.name", "Tfinal3")
    _git(root, "config", "user.email", "tfinal3@example.com")
    (root / "README.txt").write_text("tfinal3\n", encoding="utf-8")
    _git(root, "add", "README.txt")
    _git(root, "commit", "-m", "tfinal3")
    return _git(root, "rev-parse", "--verify", "HEAD")


def _inside_repository(path: Path) -> bool:
    try:
        _git(path, "rev-parse", "--show-toplevel")
    except subprocess.CalledProcessError:
        return False
    return True


def test_fresh_repository_returns_its_commit() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        sha = _commit_repository(root)
        assert _git_commit(root) == sha


def test_directory_without_repository_is_unknown() -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        if _inside_repository(root):
            pytest.skip("temporary directory is inside a git repository")
        assert _git_commit(root) == "unknown"


def test_subdirectory_of_outer_repository_is_unknown() -> None:
    with tempfile.TemporaryDirectory() as raw:
        outer = Path(raw)
        outer_sha = _commit_repository(outer)
        project = outer / "project"
        project.mkdir()
        assert not (project / ".git").exists()
        reported = _git_commit(project)
        assert reported == "unknown"
        assert reported != outer_sha
