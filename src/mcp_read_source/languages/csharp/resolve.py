"""C# call resolution over ai-context facts: MediatR, DI, gRPC, base classes, extension methods."""
from __future__ import annotations

import re
import sqlite3
from typing import TYPE_CHECKING

from mcp_read_source.languages.base import Caller, Target

if TYPE_CHECKING:
    from mcp_read_source.store import Context


MAX_BASE_DEPTH = 6
MEDIATOR_CALLS = {"Send", "Publish", "SendAsync", "PublishAsync", "CreateStream"}
CALLABLE_KINDS = ("method", "property", "minimal_api", "rpc")
TEST_PATH_RE = re.compile(r"(^|/)(tests?|[^/]*\.tests?|[^/]*tests)/", re.IGNORECASE)
GENERIC_PARAM_RE = re.compile(r"^T(\w*)$")


class Resolver:
    def __init__(self, context: Context) -> None:
        self.ctx = context

    def rpc_implementations(self, rpc: sqlite3.Row) -> list[Target]:
        service = self.ctx.type_by_id(rpc["type_id"])["name"]
        targets = []
        for derived in self.ctx.derived(f"{service}Base"):
            for method in self.ctx.methods_of(derived["id"], rpc["name"]):
                targets.append(Target(method, "gRPC server"))
        return _prefer_non_test(self.ctx, targets)

    # --- callers (the reverse of resolve) -------------------------------------------------------

    def callers(self, method: sqlite3.Row) -> list[Caller]:
        """Methods that reach `method`: calls that resolve to it (DI, MediatR, gRPC client, ...) and, for a gRPC server
        implementation, the proto rpc it serves."""
        found: dict[int, tuple[sqlite3.Row, set[int], str]] = {}
        for call in self._call_sites(method):
            if call["name"] == method["name"] and method["kind"] != "rpc" and not _accepts(method, call["argc"]):
                continue  # cheap prefilter: the argument count rules most same-named calls out before resolving
            caller = self.ctx.method(call["method_id"])
            for target in self.resolve(caller, call):
                if target.method["id"] == method["id"]:
                    found.setdefault(caller["id"], (caller, set(), target.via))[1].add(call["line"])
        for rpc in self._rpcs_served_by(method):
            found.setdefault(rpc["id"], (rpc, set(), "gRPC server"))
        return [Caller(caller, tuple(sorted(lines)), via) for caller, lines, via in found.values()]

    def _call_sites(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        """Calls that may target `method`: same name (a client call adds `Async`), or the mediator calls that send its request."""
        names = (method["name"], method["name"] + "Async") if method["kind"] == "rpc" else (method["name"],)
        sites = self.ctx.calls_named(names)
        for entry in self.ctx.entries_of(method["id"]):
            if entry["kind"] == "mediatr" and entry["detail"]:
                sites = sites + self.ctx.calls_named(tuple(MEDIATOR_CALLS), entry["detail"].split(",")[0])
        return sites

    def _rpcs_served_by(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        rpcs = []
        for owner in self._family(self.ctx.type_by_id(method["type_id"])):
            for base in self.ctx.bases(owner["id"]):
                if base["base_simple"].endswith("Base"):
                    rpcs.extend(rpc for rpc in self.ctx.proto_rpc(base["base_simple"][:-4], method["name"])
                                if any(t.method["id"] == method["id"] for t in self.rpc_implementations(rpc)))
        return rpcs

    # --- resolution ---------------------------------------------------------------------------

    def resolve(self, caller: sqlite3.Row, call: sqlite3.Row) -> list[Target]:
        name, argc, arg0 = call["name"], call["argc"], call["arg0_type"]
        caller_type = self.ctx.type_by_id(caller["type_id"])
        if name in MEDIATOR_CALLS and arg0:
            handlers = self.ctx.handlers_for(arg0)
            if handlers:
                return _prefer_non_test(self.ctx, [Target(h, f"MediatR {arg0}") for h in handlers])
        receiver = call["receiver"]
        targets: list[Target] = []
        if not call["receiver_type"] and receiver in ("", "this"):
            targets = [Target(m) for m in self._find_in_lineage(self._lineage(caller_type), name, argc)]
        elif not call["receiver_type"] and receiver == "base":
            bases = [t for t in self._lineage(caller_type) if t["id"] not in {f["id"] for f in self._family(caller_type)}]
            targets = [Target(m) for m in self._find_in_lineage(bases, name, argc)]
        else:
            for type_name, type_args in self._receiver_types(caller, caller_type, call):
                targets.extend(self._methods_on(type_name, type_args, name, argc, caller, caller_type))
        if not targets and receiver not in ("", "this", "base"):
            extensions = [m for m in self.ctx.extension_methods(name) if _accepts(m, argc + 1 if argc >= 0 else -1)]
            visible = self._visible(caller["file_id"], caller_type["namespace"])
            extensions = [m for m in extensions if self.ctx.type_by_id(m["type_id"])["namespace"] in visible] or extensions
            if 1 <= len(extensions) <= 3:
                targets = [Target(m, "extension") for m in extensions]
        unique: dict[int, Target] = {}
        for target in targets:
            unique.setdefault(target.method["id"], target)
        return list(unique.values())

    def _receiver_types(self, caller: sqlite3.Row, caller_type: sqlite3.Row,
                        call: sqlite3.Row) -> list[tuple[str, str]]:
        if call["receiver_type"]:
            return [(call["receiver_type"], "")]
        receiver = call["receiver"]
        if receiver == "?":
            return []
        segments = receiver.split(".")
        current = self._member_type(caller_type, segments[0])
        if current is None:
            for index in range(len(segments) - 1, -1, -1):
                if self.ctx.types_named(segments[index]):
                    current, segments = (segments[index], ""), segments[index:]
                    break
            else:
                return []
        for segment in segments[1:]:
            found = None
            for type_row in self._pick(self.ctx.types_named(current[0]), caller):
                found = self._member_type(type_row, segment)
                if found:
                    break
            if found is None:
                if not self.ctx.types_named(segment):
                    return []
                found = (segment, "")
            current = found
        return [current]

    def _methods_on(self, type_name: str, type_args: str, name: str, argc: int,
                    caller: sqlite3.Row, caller_type: sqlite3.Row) -> list[Target]:
        if type_name.endswith("Client") and len(type_name) > len("Client"):
            rpc_name = name[:-5] if name.endswith("Async") else name
            rpcs = self.ctx.proto_rpc(type_name[:-6], rpc_name)
            if rpcs:
                return [Target(rpc, "gRPC client") for rpc in rpcs]
        targets = []
        for type_row in self._pick(self.ctx.types_named(type_name), caller):
            if type_row["kind"] == "interface":
                registered = bool(self.ctx.registered_impls(type_row["name"]))
                via = f"{'DI' if registered else 'impl'} {type_row['name']}"
                for impl in self._implementations(type_row, type_args, caller):
                    targets.extend(Target(m, via) for m in self._find_in_lineage(self._lineage(impl), name, argc))
                continue
            for method in self._find_in_lineage(self._lineage(type_row), name, argc):
                if " abstract " in f" {method['signature']} ":
                    overrides = [Target(m, f"override of {type_row['name']}")
                                 for derived in self.ctx.derived(type_row["name"])
                                 for m in self.ctx.methods_of(derived["id"], name) if m["override"]]
                    targets.extend(overrides or [Target(method)])
                else:
                    targets.append(Target(method))
        return _prefer_non_test(self.ctx, targets)

    def _implementations(self, interface: sqlite3.Row, type_args: str, caller: sqlite3.Row,
                         depth: int = 0) -> list[sqlite3.Row]:
        registered = [t for name in self.ctx.registered_impls(interface["name"])
                      for t in self._pick(self.ctx.types_named(name), caller) if t["kind"] != "interface"]
        if registered:
            return registered
        derived = list(self.ctx.derived(interface["name"]))
        if type_args:
            exact = [d for d in derived if d["base_args"] == type_args]
            generic = [d for d in derived if d["base_args"] and all(
                GENERIC_PARAM_RE.match(arg) for arg in d["base_args"].split(","))]
            derived = exact or generic or derived
        result = [d for d in derived if d["kind"] != "interface"]
        if depth < 2:
            for sub in (d for d in derived if d["kind"] == "interface"):
                result.extend(self._implementations(sub, "", caller, depth + 1))
        return result

    def _member_type(self, type_row: sqlite3.Row, name: str) -> tuple[str, str] | None:
        for owner in self._lineage(type_row):
            rows = self.ctx.members(owner["id"], name)
            if rows and rows[0]["type_name"]:
                return rows[0]["type_name"], rows[0]["type_args"] or ""
        return None

    def _find_in_lineage(self, lineage: list[sqlite3.Row], name: str, argc: int) -> list[sqlite3.Row]:
        key = ("find", tuple(t["id"] for t in lineage), name, argc)  # hub methods resolve the same lineage per call site
        cache = self.ctx._cache
        if key not in cache:
            fallback: list[sqlite3.Row] = []
            for type_row in lineage:
                found = [m for m in self.ctx.methods_of(type_row["id"], name) if m["kind"] in CALLABLE_KINDS]
                matched = [m for m in found if _accepts(m, argc)]
                if matched:
                    fallback = matched
                    break
                if found and not fallback:
                    fallback = found
            cache[key] = fallback
        return cache[key]

    def _family(self, type_row: sqlite3.Row) -> list[sqlite3.Row]:
        """The partial declarations of one type."""
        key = ("family", type_row["id"])
        cache = self.ctx._cache
        if key not in cache:
            cache[key] = [t for t in self.ctx.types_named(type_row["name"])
                          if t["namespace"] == type_row["namespace"] and t["kind"] == type_row["kind"]] or [type_row]
        return cache[key]

    def _lineage(self, type_row: sqlite3.Row) -> list[sqlite3.Row]:
        key = ("lineage", type_row["id"])
        cache = self.ctx._cache
        if key in cache:
            return cache[key]
        seen: dict[int, sqlite3.Row] = {}
        level = self._family(type_row)
        for _ in range(MAX_BASE_DEPTH):
            next_level = []
            for row in level:
                if row["id"] in seen:
                    continue
                seen[row["id"]] = row
                for base in self.ctx.bases(row["id"]):
                    for base_row in self._pick(self.ctx.types_named(base["base_simple"]), None, row):
                        if base_row["kind"] in ("class", "record", "struct") and base_row["id"] not in seen:
                            next_level.extend(self._family(base_row))
            if not next_level:
                break
            level = next_level
        cache[key] = list(seen.values())
        return cache[key]

    def _pick(self, rows: list[sqlite3.Row], caller: sqlite3.Row | None,
              owner: sqlite3.Row | None = None) -> list[sqlite3.Row]:
        if len(rows) <= 1:
            return rows
        if caller is not None:
            visible = self._visible(caller["file_id"], self.ctx.type_by_id(caller["type_id"])["namespace"])
        elif owner is not None:
            visible = self._visible(owner["file_id"], owner["namespace"])
        else:
            return rows
        preferred = [r for r in rows if r["namespace"] in visible]
        return preferred or rows

    def _visible(self, file_id: int, namespace: str) -> set[str]:
        """Namespaces a file can reference without qualification: its usings plus its enclosing namespaces."""
        key = ("visible", file_id, namespace)
        cache = self.ctx._cache
        if key not in cache:
            parts = namespace.split(".") if namespace else []
            cache[key] = self.ctx.usings(file_id) | {".".join(parts[:i]) for i in range(1, len(parts) + 1)}
        return cache[key]


def _accepts(method: sqlite3.Row, argc: int) -> bool:
    if argc < 0:
        return True
    return method["required"] <= argc and (argc <= method["params"] or bool(method["variadic"]))


def _prefer_non_test(context: Context, targets: list[Target]) -> list[Target]:
    production = [t for t in targets if not _is_test_file(context, t.method["file_id"])]
    return production or targets


def _is_test_file(context: Context, file_id: int) -> bool:
    key = ("is_test", file_id)
    if key not in context._cache:
        context._cache[key] = bool(TEST_PATH_RE.search(context.file_path(file_id)))
    return context._cache[key]
