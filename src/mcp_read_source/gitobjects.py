"""Read-only access to git objects (loose and packed) straight from `.git` files. Never runs git.

Supports SHA-1 repositories, pack index v2 and OFS/REF deltas. Packs are opened only while an object is
read, so git can repack or delete them at any time; a missing object triggers one rescan of the packs.
"""
from __future__ import annotations

import bisect
import hashlib
import struct
import zlib
from functools import lru_cache
from pathlib import Path


MAX_DELTA_DEPTH = 250  # ponytail: recursive; deeper chains (git repack --depth>250) fail safely, make it iterative if needed
CACHE_BYTES = 64 * 1024 * 1024
TREE_MODE = 0o40000
SUBMODULE_MODE = 0o160000
SYMLINK_MODE = 0o120000


def blob_sha(data: bytes) -> bytes:
    """The git object id of a blob with this content (raw bytes)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).digest()


class GitObjectError(ValueError):
    """A safe error: the object is missing or unreadable."""


class _Pack:
    def __init__(self, idx_path: Path) -> None:
        data = idx_path.read_bytes()
        if data[:8] != b"\xfftOc\x00\x00\x00\x02":
            raise GitObjectError("Unsupported pack index")
        self.path = idx_path.with_suffix(".pack")
        self.fanout = struct.unpack(">256I", data[8:1032])
        count = self.fanout[255]
        names = 1032
        self._names = data[names:names + 20 * count]
        offsets = names + 24 * count
        self._offsets = data[offsets:offsets + 4 * count]
        self._large = data[offsets + 4 * count:]

    def find(self, sha: bytes) -> int | None:
        low = self.fanout[sha[0] - 1] if sha[0] else 0
        high = self.fanout[sha[0]]
        index = low + bisect.bisect_left(range(low, high), sha, key=lambda i: self._names[i * 20:i * 20 + 20])
        if index >= high or self._names[index * 20:index * 20 + 20] != sha:
            return None
        offset = struct.unpack_from(">I", self._offsets, index * 4)[0]
        if offset & 0x80000000:
            offset = struct.unpack_from(">Q", self._large, (offset & 0x7FFFFFFF) * 8)[0]
        return offset


class GitObjects:
    def __init__(self, common_dir: Path) -> None:
        self.objects = common_dir / "objects"
        self._packs: list[_Pack] | None = None
        self._resolved: dict[tuple[Path, int], tuple[str, bytes]] = {}
        self._resolved_bytes = 0

    def read(self, sha: str) -> tuple[str, bytes]:
        """Return (type, content) of an object: loose first, then packs (rescanned once on a miss)."""
        if len(sha) != 40:
            raise GitObjectError("Unsupported object id")
        for _ in range(2):
            found = self._read_loose(sha) or self._read_packed(bytes.fromhex(sha))
            if found is not None:
                return found
            self._packs = None
        raise GitObjectError("Object not found")

    def commit_tree(self, commit: str) -> str:
        kind, data = self.read(commit)
        if kind != "commit" or not data.startswith(b"tree "):
            raise GitObjectError("Not a commit")
        return data[5:45].decode("ascii")

    @lru_cache(maxsize=4096)
    def tree(self, sha: str) -> tuple[tuple[str, int, str], ...]:
        """Entries of a tree as (name, mode, sha)."""
        kind, data = self.read(sha)
        if kind != "tree":
            raise GitObjectError("Not a tree")
        entries, position = [], 0
        while position < len(data):
            space = data.index(b" ", position)
            end = data.index(b"\0", space)
            entries.append((data[space + 1:end].decode("utf-8", "replace"), int(data[position:space], 8),
                            data[end + 1:end + 21].hex()))
            position = end + 21
        return tuple(entries)

    def blob_at(self, tree_sha: str, relative: str) -> bytes | None:
        """Content of a file path inside a tree, or None."""
        parts = relative.split("/")
        for name in parts[:-1]:
            sub = next((sha for entry, mode, sha in self.tree(tree_sha) if entry == name and mode == TREE_MODE), None)
            if sub is None:
                return None
            tree_sha = sub
        for entry, mode, sha in self.tree(tree_sha):
            if entry == parts[-1] and mode not in (TREE_MODE, SUBMODULE_MODE, SYMLINK_MODE):
                return self.read(sha)[1]
        return None

    # --- storage ------------------------------------------------------------------------------

    def _read_loose(self, sha: str) -> tuple[str, bytes] | None:
        try:
            raw = zlib.decompress((self.objects / sha[:2] / sha[2:]).read_bytes())
        except OSError:
            return None
        except zlib.error:
            raise GitObjectError("Corrupt object") from None
        header, _, body = raw.partition(b"\0")
        return header.split(b" ", 1)[0].decode("ascii"), body

    def _pack_list(self) -> list[_Pack]:
        if self._packs is None:
            try:
                self._packs = [_Pack(path) for path in sorted((self.objects / "pack").glob("*.idx"))]
            except OSError:
                self._packs = []
        return self._packs

    def _read_packed(self, sha: bytes) -> tuple[str, bytes] | None:
        for pack in self._pack_list():
            offset = pack.find(sha)
            if offset is not None:
                try:
                    return self._unpack(pack, offset, 0)
                except OSError:
                    return None
        return None

    def _unpack(self, pack: _Pack, offset: int, depth: int) -> tuple[str, bytes]:
        key = (pack.path, offset)
        if key in self._resolved:
            return self._resolved[key]
        if depth > MAX_DELTA_DEPTH:
            raise GitObjectError("Delta chain too deep")
        with pack.path.open("rb") as handle:
            handle.seek(offset)
            head = handle.read(64)
            byte, index = head[0], 1
            kind, size, shift = (byte >> 4) & 7, byte & 15, 4
            while byte & 0x80:
                byte = head[index]
                index += 1
                size |= (byte & 0x7F) << shift
                shift += 7
            base: tuple[str, bytes] | None = None
            if kind == 6:
                byte = head[index]
                index += 1
                back = byte & 0x7F
                while byte & 0x80:
                    byte = head[index]
                    index += 1
                    back = ((back + 1) << 7) | (byte & 0x7F)
                base = self._unpack(pack, offset - back, depth + 1)
            elif kind == 7:
                base = self.read(head[index:index + 20].hex())
                index += 20
            data = _inflate(handle, offset + index, size)
        result = (base[0], _apply_delta(base[1], data)) if base else (_TYPES[kind], data)
        self._resolved[key] = result
        self._resolved_bytes += len(result[1])
        while self._resolved_bytes > CACHE_BYTES and len(self._resolved) > 1:
            self._resolved_bytes -= len(self._resolved.pop(next(iter(self._resolved)))[1])
        return result


_TYPES = {1: "commit", 2: "tree", 3: "blob", 4: "tag"}


def _inflate(handle, start: int, size: int) -> bytes:
    handle.seek(start)
    stream, out = zlib.decompressobj(), []
    while not stream.eof:
        chunk = handle.read(65536)
        if not chunk:
            raise GitObjectError("Truncated pack")
        out.append(stream.decompress(chunk))
    data = b"".join(out)
    if len(data) != size:
        raise GitObjectError("Corrupt pack object")
    return data


def _apply_delta(base: bytes, delta: bytes) -> bytes:
    position = 0

    def varint() -> int:
        nonlocal position
        value = shift = 0
        while True:
            byte = delta[position]
            position += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                return value

    if varint() != len(base):
        raise GitObjectError("Corrupt delta")
    target = varint()
    out = bytearray()
    while position < len(delta):
        op = delta[position]
        position += 1
        if op & 0x80:
            offset = length = 0
            for bit in range(4):
                if op & (1 << bit):
                    offset |= delta[position] << (8 * bit)
                    position += 1
            for bit in range(3):
                if op & (0x10 << bit):
                    length |= delta[position] << (8 * bit)
                    position += 1
            out += base[offset:offset + (length or 0x10000)]
        elif op:
            out += delta[position:position + op]
            position += op
        else:
            raise GitObjectError("Corrupt delta")
    if len(out) != target:
        raise GitObjectError("Corrupt delta")
    return bytes(out)
