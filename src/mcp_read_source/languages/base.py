"""The contract of a language pack.

A pack turns one file into facts (`parse`, pure: no I/O, no processes, picklable so batches can run in
worker processes) and resolves calls over those facts at query time (`resolver`).
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from mcp_read_source.store import Context


TEST_PATH_RE = re.compile(r"(^|/)(tests?|[^/]*\.tests?|[^/]*tests)/", re.IGNORECASE)


@dataclass(frozen=True)
class Target:
    """A resolved call target; `via` says how it was resolved (`DI IFoo`, `gRPC client`, ...)."""
    method: sqlite3.Row
    via: str = ""


@dataclass(frozen=True)
class Frame:
    """One location named by an error text: a qualified symbol and/or a build-time path and line."""
    symbol: str | None
    path: str | None
    line: int | None


@dataclass(frozen=True)
class Outgoing:
    """A call that leaves the repository. `kind` and `detail` are what the receiving side is found by: `http`
    (`VERB path`), `message` (the type and its base types, comma-joined) or `grpc` (`Service.Rpc`)."""
    line: int
    text: str         # for the reader; empty when it is only a guess, worth showing only if a receiver is found
    kind: str
    detail: str


@dataclass(frozen=True)
class Caller:
    """A method that reaches the queried one; `lines` are its call lines (none for an implicit edge, e.g. a gRPC server)."""
    method: sqlite3.Row
    lines: tuple[int, ...]
    via: str = ""


class Resolver(Protocol):
    def resolve(self, caller: sqlite3.Row, call: sqlite3.Row) -> list[Target]: ...

    def callers(self, method: sqlite3.Row) -> list[Caller]: ...

    def unverified(self, method: sqlite3.Row) -> list[sqlite3.Row]: ...

    def outgoing(self, method: sqlite3.Row) -> list[Outgoing]: ...

    def senders(self, kind: str) -> list[tuple[sqlite3.Row, Outgoing]]: ...

    def receivers(self, kind: str, detail: str) -> list[Target]: ...

    def grpc_clients(self, service: str, rpc: str) -> list[Caller]: ...

    def unknown_urls(self) -> list[sqlite3.Row]: ...

    def rpc_implementations(self, rpc: sqlite3.Row) -> list[Target]: ...


class NullResolver:
    """For a pack that only parses: files are indexed, outlined, searched and read, but no call edges are found."""

    def __init__(self, context: Context) -> None:
        pass

    def resolve(self, caller: sqlite3.Row, call: sqlite3.Row) -> list[Target]:
        return []

    def callers(self, method: sqlite3.Row) -> list[Caller]:
        return []

    def unverified(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        return []

    def outgoing(self, method: sqlite3.Row) -> list[Outgoing]:
        return []

    def senders(self, kind: str) -> list[tuple[sqlite3.Row, Outgoing]]:
        return []

    def receivers(self, kind: str, detail: str) -> list[Target]:
        return []

    def grpc_clients(self, service: str, rpc: str) -> list[Caller]:
        return []

    def unknown_urls(self) -> list[sqlite3.Row]:
        return []

    def rpc_implementations(self, rpc: sqlite3.Row) -> list[Target]:
        return []


def compose_route(type_route: str | None, method_route: str | None, type_name: str, method_name: str) -> str:
    controller = type_name[:-len("Controller")] if type_name.endswith("Controller") else type_name
    method_route = method_route or ""
    if method_route.startswith(("/", "~/")):
        route = "/" + method_route.lstrip("~/")
    else:
        parts = [part.strip("/") for part in (type_route or "", method_route) if part and part.strip("/")]
        route = "/" + "/".join(parts)
    route = re.sub(r"\[controller\]", controller, route, flags=re.IGNORECASE)
    return re.sub(r"\[action\]", method_name, route, flags=re.IGNORECASE)


@dataclass(frozen=True)
class LanguagePack:
    name: str
    suffixes: tuple[str, ...]          # file extensions the pack indexes
    langs: tuple[str, ...]             # values the pack stores in `files.lang`
    parse: Callable[[str, bytes], dict[str, Any]]
    resolver: Callable[[Context], Resolver] = NullResolver
    frames: Callable[[str], list[Frame]] | None = None   # reads stack traces / log lines (source__locate)
