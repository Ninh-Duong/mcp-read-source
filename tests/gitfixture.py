"""Real git repositories for tests (test code may run git; the MCP itself may not except ls-remote/fetch)."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
         "-c", "core.autocrlf=false", "-c", "init.defaultBranch=main", *args],
        cwd=cwd, capture_output=True, text=True, check=False, env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"},
    )
    if result.returncode:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def commit(root: Path, files: dict[str, str], message: str = "c") -> str:
    write_files(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-m", message)
    return git(root, "rev-parse", "HEAD")


def remove_tree(path: Path) -> None:
    """rmtree that also removes git's read-only object files on Windows."""
    shutil.rmtree(path, onexc=lambda function, target, _error: (os.chmod(target, stat.S_IWRITE), function(target)))
