"""C# call resolution over ai-context facts: MediatR, DI, gRPC, base classes, extension methods."""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING

from mcp_read_source.languages.base import TEST_PATH_RE, Caller, Outgoing, Target, compose_route

if TYPE_CHECKING:
    from mcp_read_source.store import Context


MAX_BASE_DEPTH = 6
MEDIATOR_CALLS = {"Send", "Publish", "SendAsync", "PublishAsync", "CreateStream"}
CALLABLE_KINDS = ("method", "property", "minimal_api", "rpc")
GENERIC_PARAM_RE = re.compile(r"^T(\w*)$")


class Resolver:
    def __init__(self, context: Context) -> None:
        self.ctx = context

    def rpc_implementations(self, rpc: sqlite3.Row) -> list[Target]:
        return self._servers(self.ctx.type_by_id(rpc["type_id"])["name"], rpc["name"])

    def _servers(self, service: str, rpc: str) -> list[Target]:
        return _prefer_non_test(self.ctx, [Target(method, "gRPC server") for derived in self.ctx.derived(f"{service}Base")
                                           for method in self.ctx.methods_of(derived["id"], rpc)])

    # --- callers (the reverse of resolve) -------------------------------------------------------

    def callers(self, method: sqlite3.Row) -> list[Caller]:
        """Methods that reach `method`: calls that resolve to it (DI, MediatR, gRPC client, ...) and, for a gRPC server
        implementation, the proto rpc it serves."""
        found: dict[int, tuple[sqlite3.Row, set[int], str]] = {}
        wanted = {method["id"], *(m["id"] for m in self._stand_ins(method))}
        for key in self._call_keys(method):
            uses, _ = self._uses(*key)
            for target_id in wanted:
                for call, via in uses.get(target_id, ()):
                    if method["kind"] != "rpc" and not via.startswith(("HTTP", "message", "MediatR")) \
                            and not _accepts(method, call["argc"]):
                        continue
                    caller = self.ctx.method(call["method_id"])
                    found.setdefault(caller["id"], (caller, set(), via))[1].add(call["line"])
        for rpc in self._rpcs_served_by(method):
            found.setdefault(rpc["id"], (rpc, set(), "gRPC server"))
        if method["kind"] == "constructor":
            owner = self.ctx.type_by_id(method["type_id"])
            created = any(not _is_test_file(self.ctx, caller["file_id"]) for caller, _, _ in found.values())
            if not created or self.ctx.is_registered(owner["name"]):  # the container runs it before any member
                for part in self._family(owner):
                    for member in self.ctx.methods_of(part["id"]):
                        if member["kind"] != "constructor":
                            found.setdefault(member["id"], (member, set(), "created before use"))
        return [Caller(caller, tuple(sorted(lines)), via) for caller, lines, via in found.values()]

    def _stand_ins(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        """The methods a call to an interface or abstract `method` resolves to instead of to `method` itself."""
        owner = self.ctx.type_by_id(method["type_id"])
        if owner["kind"] == "interface":
            return [m for impl in self._implementations(owner, "", method)
                    for m in self._find_in_lineage(self._lineage(impl), method["name"], method["params"])]
        return self._overrides(method) if _has_modifier(method, "abstract") else []

    def unverified(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        """Uses of the same name on a receiver whose type is unknown (`var x = Create(); x.Run()`): `method` may be
        the target. A PascalCase receiver that resolves to nothing is a type outside the repository, so not listed."""
        if method["kind"] not in ("method", "property"):
            return []
        wanted = "ref" if method["kind"] == "property" else "call"
        return [call for call in self._uses((method["name"],))[1]
                if call["kind"] == wanted and _accepts(method, call["argc"])]

    def _call_keys(self, method: sqlite3.Row) -> list[tuple]:
        """The `_uses` groups that may target `method`: same name (a client call adds `Async`), or the mediator calls
        that send its request."""
        keys: list[tuple] = [((method["name"], method["name"] + "Async") if method["kind"] == "rpc" else (method["name"],),)]
        keys += [(tuple(sorted(MEDIATOR_CALLS)), entry["detail"].split(",")[0])
                 for entry in self.ctx.entries_of(method["id"]) if entry["kind"] == "mediatr" and entry["detail"]]
        # a request or a message names its target by URL or type, so all of them are resolved together
        kinds = {entry["kind"].rstrip("?") for entry in self.ctx.entries_of(method["id"])}
        return keys + [(kind,) for kind in sorted(kinds & {"http", "message"})]

    def _uses(self, names: tuple[str, ...] | str, arg0: str | None = None) -> tuple[dict[int, list], list[sqlite3.Row]]:
        """Every use of the names, resolved once per index generation: {target method: [(call, via)]}, and the uses
        whose receiver type is unknown. Without this, climbing from a shared method resolves the same calls per caller."""
        key = ("uses", names, arg0)
        if key not in self.ctx.shared:
            uses: dict[int, list] = {}
            unknown = []
            for call in self.ctx.outgoing_calls(names) if isinstance(names, str) else self.ctx.calls_named(names, arg0):
                caller = self.ctx.method(call["method_id"])
                targets = self.resolve(caller, call)
                for target in targets:
                    uses.setdefault(target.method["id"], []).append((call, target.via))
                if not targets and self._is_unknown(caller, call):
                    unknown.append(call)
            self.ctx.shared[key] = uses, unknown
        return self.ctx.shared[key]

    def _is_unknown(self, caller: sqlite3.Row, call: sqlite3.Row) -> bool:
        receiver = call["receiver"]
        return not (receiver in ("", "this", "base") or call["receiver_type"] or receiver[:1].isupper()
                    or _is_test_file(self.ctx, caller["file_id"])
                    or self._receiver_types(caller, self.ctx.type_by_id(caller["type_id"]), call))

    def _rpcs_served_by(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        rpcs = []
        for owner in self._family(self.ctx.type_by_id(method["type_id"])):
            for base in self.ctx.bases(owner["id"]):
                if base["base_simple"].endswith("Base"):
                    rpcs.extend(rpc for rpc in self.ctx.proto_rpc(base["base_simple"][:-4], method["name"])
                                if any(t.method["id"] == method["id"] for t in self.rpc_implementations(rpc)))
        return rpcs

    # --- calls that leave the process ---------------------------------------------------------

    def outgoing(self, method: sqlite3.Row) -> list[Outgoing]:
        """The requests and messages of `method` whose receiving side is not in the repository or not known."""
        if method["kind"] == "rpc":
            name = f"{self.ctx.type_by_id(method['type_id'])['name']}.{method['name']}"
            return [] if self.rpc_implementations(method) else [Outgoing(method["start_line"], f"gRPC {name}", "grpc", name)]
        return [out for call in self.ctx.calls(method["id"]) if (out := self._outgoing(method, call)) is not None]

    def _outgoing(self, method: sqlite3.Row, call: sqlite3.Row) -> Outgoing | None:
        kind, _, rest = call["detail"].partition(" ")
        if kind == "http" and self._is_request(method, call):
            verb, _, path = rest.partition(" ")
            routes, exact = self._foreign_routes(method, verb, path)
            text = "" if routes else f"HTTP {verb} {'(URL built at run time)' if path == '?' else path}"
            return None if exact else Outgoing(call["line"], text, "http", rest)
        if kind == "message" and call["arg0_type"] and not self.ctx.handlers_for(call["arg0_type"]):
            # every consumer gets a message, so one that is received here may also be received elsewhere
            text = "" if self.resolve(method, call) else f"message {call['arg0_type']}"
            return Outgoing(call["line"], text, "message", ",".join(self._message_types(call["arg0_type"])))
        if kind or call["kind"] != "call" or call["receiver"] in ("", "this", "base"):
            return None
        # a client generated from a proto that is not here (a package): a guess until a linked repository serves it
        for name, _ in self._receiver_types(method, self.ctx.type_by_id(method["type_id"]), call):
            if name.endswith("Client") and len(name) > len("Client") and not self.resolve(method, call):
                return Outgoing(call["line"], "", "grpc", f"{name[:-6]}.{call['name'].removesuffix('Async')}")
        return None

    def senders(self, kind: str) -> list[tuple[sqlite3.Row, Outgoing]]:
        key = ("senders", kind)
        if key not in self.ctx.shared:
            rows = [(self.ctx.method(call["method_id"]), call) for call in self.ctx.outgoing_calls(kind)]
            self.ctx.shared[key] = [(method, out) for method, call in rows if (out := self._outgoing(method, call)) is not None]
        return self.ctx.shared[key]

    def receivers(self, kind: str, detail: str) -> list[Target]:
        if kind == "http":
            verb, _, path = detail.partition(" ")
            return [Target(m, f"HTTP {detail}") for m in self._routes(verb, path)[0]] if path != "?" else []
        if kind == "message":
            return self._consumers(detail.split(","), detail.split(",")[0])
        service, _, rpc = detail.partition(".")
        return [Target(t.method, f"gRPC {detail}") for t in self._servers(service, rpc)]

    def grpc_clients(self, service: str, rpc: str) -> list[Caller]:
        """Who calls an rpc that another repository serves: its declaration here, else the calls on its client type."""
        declared = self.ctx.proto_rpc(service, rpc)
        if declared:
            return [] if self._servers(service, rpc) else [Caller(m, (), f"gRPC {service}.{rpc}") for m in declared]
        found: dict[int, tuple[sqlite3.Row, set[int]]] = {}
        for call in self.ctx.calls_named((rpc, rpc + "Async")):
            method = self.ctx.method(call["method_id"])
            out = self._outgoing(method, call)
            if out is not None and (out.kind, out.detail) == ("grpc", f"{service}.{rpc}"):
                found.setdefault(method["id"], (method, set()))[1].add(call["line"])
        return [Caller(method, tuple(sorted(lines)), f"gRPC {service}.{rpc}") for method, lines in found.values()]

    def unknown_urls(self) -> list[sqlite3.Row]:
        return [call for call in self.ctx.outgoing_calls("http") if call["detail"].endswith(" ?")
                and self._is_request(caller := self.ctx.method(call["method_id"]), call)
                and not _is_test_file(self.ctx, caller["file_id"])]

    def _is_request(self, caller: sqlite3.Row, call: sqlite3.Row) -> bool:
        """`GetAsync` is also a name for repositories and caches: it is a request on an HttpClient, or with a URL path."""
        if call["kind"] == "new" or "/" in call["detail"]:
            return True
        types = self._receiver_types(caller, self.ctx.type_by_id(caller["type_id"]), call)
        return any(name.endswith("HttpClient") for name, _ in types)

    def _remote_targets(self, call: sqlite3.Row) -> list[Target]:
        """The routes a request matches or the consumers of a message (also those of its base types)."""
        kind, _, rest = call["detail"].partition(" ")
        if kind == "http":
            verb, _, path = rest.partition(" ")
            caller = self.ctx.method(call["method_id"])
            if not self._is_request(caller, call):
                return []
            return [Target(m, f"HTTP {verb} {path}") for m in self._foreign_routes(caller, verb, path)[0]]
        message = call["arg0_type"] if kind == "message" else ""
        return self._consumers(self._message_types(message), message) if message else []

    def _message_types(self, message: str) -> list[str]:
        names = [message]
        for name in names:  # grows with the base types
            names += [b["base_simple"] for t in self.ctx.types_named(name) for b in self.ctx.bases(t["id"])
                      if b["base_simple"] not in names]
        return names

    def _consumers(self, names: list[str], message: str) -> list[Target]:
        found = {method["id"]: method for name in names for method in self.ctx.consumers_of(name)}
        return _prefer_non_test(self.ctx, [Target(method, f"message {message}") for method in found.values()])

    def _foreign_routes(self, caller: sqlite3.Row, verb: str, path: str) -> tuple[list[sqlite3.Row], bool]:
        """`_routes` without those of the caller's own project: a gateway often exposes the path it forwards."""
        if path == "?":
            return [], False
        own = self._project(caller)
        return self._routes(verb, path, lambda row: row["id"] != caller["id"] and (own is None or self._project(row) != own))

    def _project(self, method: sqlite3.Row) -> str | None:
        """The directory of the project file a method belongs to."""
        path = self.ctx.file_path(method["file_id"])
        return max((row["dir"] for row in self.ctx.services() if not row["dir"] or path.startswith(row["dir"] + "/")),
                   key=len, default=None)

    def _routes(self, verb: str, path: str,
                allowed: Callable[[sqlite3.Row], bool] = lambda row: True) -> tuple[list[sqlite3.Row], bool]:
        """The entries whose route fits a request path, the closest only, and whether they fit it as a whole. Segments are compared from the end, because
        the base address of the client may hold the first ones."""
        key = "http_routes"
        if key not in self.ctx.shared:
            self.ctx.shared[key] = [
                (row["http_method"], [part.casefold() for part in compose_route(
                    row["type_route"], row["route"], row["type_name"], row["name"]).split("/") if part], row)
                for row in self.ctx.http_entries()]
        wanted = path.casefold().split("/")
        best, found = (0, 0), []
        for method, route, row in self.ctx.shared[key]:
            if method != verb and "ANY" not in (method, verb):
                continue
            pairs = list(zip(reversed(wanted), reversed(route)))
            if not all(a == b or "{" in a or "{" in b for a, b in pairs):
                continue
            score = (int(len(wanted) == len(route)), sum(a == b and "{" not in a for a, b in pairs))
            if score[1] and score >= best and allowed(row):
                found = [*found, row] if score == best else [row]
                best = score
        return found, bool(best[0])

    # --- resolution ---------------------------------------------------------------------------

    def resolve(self, caller: sqlite3.Row, call: sqlite3.Row) -> list[Target]:
        name, argc, arg0 = call["name"], call["argc"], call["arg0_type"]
        caller_type = self.ctx.type_by_id(caller["type_id"])
        if name in MEDIATOR_CALLS and arg0:
            handlers = self.ctx.handlers_for(arg0)
            if handlers:
                return _prefer_non_test(self.ctx, [Target(h, f"MediatR {arg0}") for h in handlers])
        receiver = call["receiver"]
        targets: list[Target] = self._remote_targets(call) if call["detail"] else []
        if call["kind"] == "new":
            return targets or self._constructors(caller, caller_type, call)
        remote, targets = targets, []
        if not call["receiver_type"] and receiver in ("", "this"):
            targets = self._dispatch(self._find_in_lineage(self._lineage(caller_type), name, argc))
        elif not call["receiver_type"] and receiver == "base":
            bases = [t for t in self._lineage(caller_type) if t["id"] not in {f["id"] for f in self._family(caller_type)}]
            targets = [Target(m) for m in self._find_in_lineage(bases, name, argc)]
        else:
            for type_name, type_args in self._receiver_types(caller, caller_type, call):
                targets.extend(self._methods_on(type_name, type_args, name, argc, caller, caller_type))
        if not targets and receiver not in ("", "this", "base") and call["kind"] != "ref":
            extensions = [m for m in self.ctx.extension_methods(name) if _accepts(m, argc + 1 if argc >= 0 else -1)]
            visible = self._visible(caller["file_id"], caller_type["namespace"])
            extensions = [m for m in extensions if self.ctx.type_by_id(m["type_id"])["namespace"] in visible] or extensions
            if 1 <= len(extensions) <= 3:
                targets = [Target(m, "extension") for m in extensions]
        unique: dict[int, Target] = {}
        for target in targets + remote:
            unique.setdefault(target.method["id"], target)
        return list(unique.values())

    def _constructors(self, caller: sqlite3.Row, caller_type: sqlite3.Row, call: sqlite3.Row) -> list[Target]:
        if call["receiver"] == "base":
            family = {t["id"] for t in self._family(caller_type)}
            created = [t for t in self._lineage(caller_type) if t["id"] not in family][:1]
        else:
            created = self._pick(self.ctx.types_named(call["name"]), caller)
        found = [m for t in created for part in self._family(t) for m in self.ctx.methods_of(part["id"], t["name"])
                 if m["kind"] == "constructor" and _accepts(m, call["argc"])]
        return [Target(m, "new") for m in {m["id"]: m for m in found}.values()]

    def _dispatch(self, methods: list[sqlite3.Row], via: str = "") -> list[Target]:
        """What a call on a declared type may run: the method itself unless it is abstract, and every override."""
        targets = []
        for method in methods:
            overrides = self._overrides(method)
            if not overrides or not _has_modifier(method, "abstract"):
                targets.append(Target(method, via))
            owner = self.ctx.type_by_id(method["type_id"])["name"]
            targets.extend(Target(m, f"override of {owner}") for m in overrides)
        return targets

    def _overrides(self, method: sqlite3.Row) -> list[sqlite3.Row]:
        if not _has_modifier(method, "abstract", "virtual", "override"):
            return []
        key = ("overrides", method["id"])
        cache = self.ctx._cache
        if key not in cache:
            cache[key] = [m for t in self._descendants(self.ctx.type_by_id(method["type_id"]))
                          for m in self.ctx.methods_of(t["id"], method["name"])
                          if m["override"] and m["params"] == method["params"]]
        return cache[key]

    def _descendants(self, type_row: sqlite3.Row) -> list[sqlite3.Row]:
        """Every class below `type_row`; a same-named base in another namespace does not count."""
        key = ("descendants", type_row["id"])
        cache = self.ctx._cache
        if key not in cache:
            found: dict[int, sqlite3.Row] = {}
            level = [type_row]
            while level:
                below = []
                for row in level:
                    family = {t["id"] for t in self._family(row)}
                    for derived in self.ctx.derived(row["name"]):
                        bases = self._pick(self.ctx.types_named(row["name"]), None, derived)
                        if derived["id"] not in found and derived["id"] != type_row["id"] \
                                and any(base["id"] in family for base in bases):
                            found[derived["id"]] = derived
                            below.append(derived)
                level = below
            cache[key] = list(found.values())
        return cache[key]

    def _interface_methods(self, interface: sqlite3.Row, name: str, argc: int) -> list[sqlite3.Row]:
        """The declarations of a member in an interface or the interfaces it extends."""
        seen: dict[int, sqlite3.Row] = {}
        level = [interface]
        while level:
            for row in level:
                seen[row["id"]] = row
            level = [base for row in level for b in self.ctx.bases(row["id"])
                     for base in self._pick(self.ctx.types_named(b["base_simple"]), None, row)
                     if base["kind"] == "interface" and base["id"] not in seen]
        return [m for row in seen.values() for m in self.ctx.methods_of(row["id"], name) if _accepts(m, argc)]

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
                found: list[Target] = []
                for impl in self._implementations(type_row, type_args, caller):
                    methods = self._find_in_lineage(self._lineage(impl), name, argc)
                    # a registration names the exact class; otherwise a subclass may be behind the interface
                    found.extend([Target(m, via) for m in methods] if registered else self._dispatch(methods, via))
                targets.extend(found or [Target(m, f"{type_row['name']}, no implementation indexed")
                                         for m in self._interface_methods(type_row, name, argc)])
                continue
            targets.extend(self._dispatch(self._find_in_lineage(self._lineage(type_row), name, argc)))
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


def _has_modifier(method: sqlite3.Row, *modifiers: str) -> bool:
    return not set(modifiers).isdisjoint(method["signature"].partition("(")[0].split())


def _prefer_non_test(context: Context, targets: list[Target]) -> list[Target]:
    production = [t for t in targets if not _is_test_file(context, t.method["file_id"])]
    return production or targets


def _is_test_file(context: Context, file_id: int) -> bool:
    key = ("is_test", file_id)
    if key not in context._cache:
        context._cache[key] = bool(TEST_PATH_RE.search(context.file_path(file_id)))
    return context._cache[key]
