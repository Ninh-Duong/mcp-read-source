"""Keep one declared remote branch fresh: TTL, then `git ls-remote`, then `git fetch` of that one branch.

These two commands are the only processes the MCP runs (constitution, Amendment A). Fixed argv without a
shell, hooks and auto-maintenance off, no prompts, a timeout. They write only to `.git/objects` and
`refs/remotes`; nothing is checked out or merged. Remote urls and git's stderr are never returned or logged.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from mcp_read_source.gitmeta import read_ref


FETCH_MODES = ("auto", "off")
_BRANCH_RE = re.compile(r"^(?!-)[A-Za-z0-9._/-]{1,200}$")
_SECTION_RE = re.compile(r'^\s*\[remote "((?!-)[A-Za-z0-9._-]+)"\]\s*$')
_URL_RE = re.compile(r"^\s*url\s*=\s*(.+?)\s*$", re.IGNORECASE)
_USERINFO_RE = re.compile(r"^([a-z][a-z0-9+.-]*://)[^/@]*@", re.IGNORECASE)
_NO_HOOKS = str(Path(tempfile.gettempdir()) / "mcp-read-source-no-hooks")


@dataclass(frozen=True)
class RemoteConfig:
    """Per-project source settings: which remote, which branch per environment, how often to fetch."""
    url: str | None = None
    environments: dict[str, str] = field(default_factory=dict)
    default_env: str | None = None
    mode: str = "auto"
    min_interval: float = 60.0
    timeout: float = 30.0


@dataclass(frozen=True)
class BranchRef:
    """A declared remote branch to read instead of the working tree; `env` is the environment it was chosen by."""
    branch: str
    config: RemoteConfig
    env: str | None = None


def valid_branch(name: object) -> bool:
    return isinstance(name, str) and bool(_BRANCH_RE.fullmatch(name)) and ".." not in name \
        and "//" not in name and not name.endswith(("/", ".lock"))


class RemoteError(ValueError):
    """A safe configuration error (never contains a url or path)."""


def remote_name(common_dir: Path, url: str | None) -> str:
    """The remote of the repository whose url equals the configured one (`origin` when none is configured)."""
    remotes: dict[str, str] = {}
    current = None
    try:
        lines = (common_dir / "config").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        section = _SECTION_RE.match(line)
        if section:
            current = section.group(1)
        elif line.lstrip().startswith("["):
            current = None
        elif current and (match := _URL_RE.match(line)):
            remotes.setdefault(current, match.group(1).strip('"').replace("\\\\", "\\"))
    if url is None:
        if "origin" not in remotes:
            raise RemoteError("The repository has no remote named origin")
        return "origin"
    wanted = _normalize(url)
    for name, value in remotes.items():
        if _normalize(value) == wanted:
            return name
    raise RemoteError("The configured url matches no remote of the repository")


def _normalize(url: str) -> str:
    return _USERINFO_RE.sub(r"\1", url.strip().replace("\\", "/")).rstrip("/").removesuffix(".git").casefold()


class RemoteSync:
    def __init__(self) -> None:
        self._checked: dict[tuple[Path, str, str], tuple[float, str]] = {}

    def sync(self, common_dir: Path, remote: str, branch: str, config: RemoteConfig) -> str:
        """Bring `refs/remotes/<remote>/<branch>` up to date; returns a status line for result headers."""
        if config.mode == "off":
            return "fetch off"
        key, now = (common_dir, remote, branch), time.monotonic()
        last = self._checked.get(key)
        if last is None or now - last[0] >= config.min_interval:
            last = self._checked[key] = (now, _refresh(common_dir, remote, branch, config.timeout))
        return f"{last[1]}, checked {round(now - last[0])}s ago"


def _refresh(common_dir: Path, remote: str, branch: str, timeout: float) -> str:
    listed = _git(common_dir, timeout, "ls-remote", "--heads", remote, f"refs/heads/{branch}")
    if listed is None:
        return "unreachable"
    line = listed.splitlines()[0] if listed.strip() else ""
    if not line:
        return "branch missing on remote"
    if line.split("\t")[0] == read_ref(common_dir, common_dir, f"refs/remotes/{remote}/{branch}"):
        return "up to date"
    fetched = _git(common_dir, timeout, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                   remote, f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}")
    return "unreachable" if fetched is None else "fetched"


def _git(common_dir: Path, timeout: float, *args: str) -> str | None:
    """Run git with a fixed, hardened command line; stdout on success, None on any failure."""
    command = ["git", "-c", f"core.hooksPath={_NO_HOOKS}", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
               "-c", "core.fsmonitor=false", f"--git-dir={common_dir}", *args]
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False,
                                stdin=subprocess.DEVNULL, env=environment, cwd=tempfile.gettempdir())
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None
