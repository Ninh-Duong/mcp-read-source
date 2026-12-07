"""Where an index is built from: the working tree, or the tree of one commit read from git objects.

`listing` returns `{relative path: (size, mtime_ns, blob sha or None)}`: a working tree is compared by
(size, mtime), a commit by blob sha. `read` returns the file bytes, or None if unavailable or over the size limit.
"""
from __future__ import annotations

from pathlib import Path

from mcp_read_source.gitobjects import SUBMODULE_MODE, SYMLINK_MODE, TREE_MODE, GitObjectError, GitObjects
from mcp_read_source.paths import MAX_FILE_BYTES, SKIP_DIRS, is_generated, is_skipped_path, iter_index_files


Listing = dict[str, tuple[int, int, bytes | None]]


class WorkTree:
    def __init__(self, root: Path) -> None:
        self.root = root

    def listing(self, suffixes: tuple[str, ...]) -> Listing:
        return {relative: (size, mtime, None) for relative, size, mtime in iter_index_files(self.root, suffixes)}

    def read(self, relative: str) -> bytes | None:
        try:
            return (self.root / relative).read_bytes()
        except OSError:
            return None


class GitTree:
    def __init__(self, objects: GitObjects, commit: str) -> None:
        self.objects = objects
        self.commit = commit
        self._tree: str | None = None

    @property
    def tree(self) -> str:
        if self._tree is None:
            self._tree = self.objects.commit_tree(self.commit)
        return self._tree

    def listing(self, suffixes: tuple[str, ...] | None) -> Listing:
        """Every file that is neither skipped nor generated (only those with `suffixes` when given)."""
        found: Listing = {}
        self._walk(self.tree, "", suffixes, found)
        return found

    def _walk(self, tree: str, prefix: str, suffixes: tuple[str, ...] | None, found: Listing) -> None:
        for name, mode, sha in self.objects.tree(tree):
            if mode == TREE_MODE:
                if name.casefold() not in SKIP_DIRS:
                    self._walk(sha, f"{prefix}{name}/", suffixes, found)
            elif mode not in (SUBMODULE_MODE, SYMLINK_MODE):
                relative = prefix + name
                if (suffixes is None or name.casefold().endswith(suffixes)) \
                        and not is_generated(relative) and not is_skipped_path(relative):
                    found[relative] = (0, 0, bytes.fromhex(sha))

    def read(self, relative: str) -> bytes | None:
        try:
            blob = self.objects.blob_at(self.tree, relative)
        except GitObjectError:
            return None
        return blob if blob is not None and len(blob) <= MAX_FILE_BYTES else None
