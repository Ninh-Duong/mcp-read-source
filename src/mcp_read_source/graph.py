"""Query-time resolution over ai-context facts: entries, call targets, trace trees and outlines."""
from __future__ import annotations

import difflib
import os
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from mcp_read_source import languages
from mcp_read_source.languages.base import TEST_PATH_RE, Frame, Resolver, Target, compose_route
from mcp_read_source.store import Context


MAX_TRACE_LINES = 3000
MAX_TRACE_DEPTH = 400
DEFAULT_CALLERS_DEPTH = 8
MAX_CALLERS_LINES = 400
MAX_AFFECTED_NODES = 20_000
MAX_RELATIONS = 30
MAX_FLOW_STEPS = 60
LOCATION_RE = re.compile(r"^(?P<path>[^:]+):(?P<line>\d+)$")


class GraphError(ValueError):
    """A safe lookup error for tool callers."""


@dataclass
class Impact:
    """What a change to some methods reaches, and what could not be checked."""
    entries: list[tuple[str, str | None]] = field(default_factory=list)      # (name, service)
    roots: list[tuple[str, str]] = field(default_factory=list)               # (method, why nothing calls it)
    tests: int = 0
    direct_callers: int = 0
    direct_services: int = 0
    unknown_urls: list[str] = field(default_factory=list)                    # HTTP calls that may reach an HTTP entry
    unverified: list[str] = field(default_factory=list)                      # path:line of same-named calls
    unreadable: list[str] = field(default_factory=list)                      # aliases of linked projects
    partial: bool = False


class Links:
    """The repositories a query may continue in, opened only when something leaves the current one. `links` says which
    projects each project calls; without any, a query stays in its repository."""

    def __init__(self, links: dict[str, tuple[str, ...]] | None = None,
                 open_context: Callable[[str], Context | None] = lambda alias: None) -> None:
        self._links, self._open = links or {}, open_context
        self._graphs: dict[str, Graph | None] = {}

    @property
    def opened(self) -> list[Context]:
        return [graph.ctx for graph in self._graphs.values() if graph is not None and graph.prefix]

    @property
    def unreadable(self) -> list[str]:
        return [alias for alias, graph in self._graphs.items() if graph is None]

    def add(self, graph: Graph) -> None:
        self._graphs[graph.ctx.alias] = graph

    def below(self, graph: Graph) -> list[Graph]:
        return self._get(self._links.get(graph.ctx.alias, ()))

    def is_linked(self, graph: Graph) -> bool:
        """Whether `above` has anything to open."""
        return any(graph.ctx.alias in targets for targets in self._links.values())

    def above(self, graph: Graph) -> list[Graph]:
        return self._get(alias for alias, targets in self._links.items() if graph.ctx.alias in targets)

    def _get(self, aliases: Iterable[str]) -> list[Graph]:
        found = []
        for alias in aliases:
            if alias not in self._graphs:
                context = self._open(alias)
                self._graphs[alias] = None if context is None else Graph(context, self, f"{alias}:")
            if self._graphs[alias] is not None:
                found.append(self._graphs[alias])
        return found


class Graph:
    def __init__(self, context: Context, links: Links | None = None, prefix: str = "") -> None:
        """`prefix` marks what comes from a linked repository (`orders:`); the repository that was asked for has none."""
        self.ctx = context
        self.prefix = prefix
        self.links = links or Links()
        if not prefix:
            self.links.add(self)

    def _resolver(self, method: sqlite3.Row) -> Resolver:
        """The resolver of the language pack that owns the method's file."""
        return languages.pack_for_lang(self.ctx.file_lang(method["file_id"])).resolver(self.ctx)

    # --- entries ------------------------------------------------------------------------------

    # --- services (one per project file) ------------------------------------------------------

    def services(self) -> list[dict[str, Any]]:
        """Services with the services they depend on (resolved from project references) and who depends on them."""
        if "services" not in self.ctx.shared:
            rows = self.ctx.services()
            by_file = {row["project_file"]: row["name"] for row in rows}
            services = [{
                "name": row["name"], "kind": row["kind"], "dir": row["dir"], "target": row["target"],
                "root_namespace": row["root_namespace"], "packages": row["packages"].splitlines() if row["packages"] else [],
                "depends_on": sorted(by_file[ref] for ref in row["refs"].splitlines() if ref in by_file),
            } for row in rows]
            for service in services:
                service["depended_on_by"] = sorted(s["name"] for s in services if service["name"] in s["depends_on"])
            self.ctx.shared["services"] = services
        return self.ctx.shared["services"]

    def service_of(self, path: str) -> str | None:
        """The service whose project directory is the longest prefix of `path`. ponytail: two projects in one
        directory are not told apart (the first by name wins)."""
        if "service_dirs" not in self.ctx.shared:
            owners: dict[str, str] = {}
            for service in self.services():
                owners.setdefault(service["dir"], service["name"])
            self.ctx.shared["service_dirs"] = owners
        owners, parts = self.ctx.shared["service_dirs"], path.split("/")[:-1]
        return next((owners[d] for end in range(len(parts), -1, -1) if (d := "/".join(parts[:end])) in owners), None)

    def resolve_service(self, name: str) -> str:
        """A service by name, tolerating case, a fragment or a typo."""
        folded = {service["name"].casefold(): service["name"] for service in self.services()}
        wanted = name.strip().casefold()
        if wanted in folded:
            return folded[wanted]
        matches = [full for key, full in folded.items() if wanted in key] \
            or [folded[key] for key in difflib.get_close_matches(wanted, folded, n=5, cutoff=0.6)]
        if len(matches) == 1:
            return matches[0]
        raise GraphError(f"Several services match: {', '.join(matches)}" if matches
                         else f"No service matches. Known: {', '.join(list(folded.values())[:20]) or 'none'}")

    # --- entries ------------------------------------------------------------------------------

    def entries(self) -> list[dict[str, Any]]:
        if "entries" in self.ctx.shared:
            return self.ctx.shared["entries"]
        result = []
        for row in self.ctx.entry_rows():
            path = self.ctx.file_path(row["file_id"])
            handler = f"{row['type_name']}.{row['name']}" if row["type_kind"] != "minimal_api" else row["name"]
            if row["entry_kind"] == "http":
                route = compose_route(row["type_route"], row["route"], row["type_name"], row["name"])
                name = f"{row['http_method']} {route}"
                keys = [name, route, route.lstrip("/"), handler, row["type_name"], row["name"]]
            elif row["entry_kind"] == "grpc":
                name = f"{row['entry_detail']}.{row['name']}"
                keys = [name, handler, row["type_name"], row["name"], row["entry_detail"]]
            elif row["entry_kind"] == "message":
                name = f"message {row['entry_detail']} -> {handler}"
                keys = [name, row["entry_detail"], handler, row["type_name"]]
            else:
                request = (row["entry_detail"] or "").split(",")[0]
                name = f"{request} -> {handler}"
                keys = [request, handler, row["type_name"]]
            service = self.service_of(path)
            result.append({
                **({"service": service} if service else {}),
                "id": f"{path}:{row['start_line']}", "kind": row["entry_kind"], "name": name, "handler": handler,
                "path": path, "line": row["start_line"], "end_line": row["end_line"],
                "_keys": [key.casefold() for key in keys if key], "_method": row["id"],
            })
        result.sort(key=lambda entry: (entry["kind"], entry["name"]))
        self.ctx.shared["entries"] = result
        return result

    def find_entries(self, query: str, kind: str | None = None, limit: int = 20,
                     service: str | None = None) -> tuple[list[dict[str, Any]], int]:
        needle = query.strip().casefold()
        candidates = [entry for entry in self.entries()
                      if (not kind or entry["kind"] == kind) and (not service or entry.get("service") == service)]
        scored = []
        for entry in candidates:
            keys = entry["_keys"]
            if needle in keys:
                scored.append((3.0, entry))
            elif any(needle in key for key in keys):
                scored.append((2.0 + 1.0 / (1 + min(len(key) for key in keys if needle in key)), entry))
        if not scored:
            matcher = SequenceMatcher(None, "", needle)
            for entry in candidates:
                best = 0.0
                for key in entry["_keys"]:
                    matcher.set_seq1(key)
                    if matcher.real_quick_ratio() > best and matcher.quick_ratio() > best:
                        best = max(best, matcher.ratio())
                if best >= 0.6:
                    scored.append((best, entry))
        scored.sort(key=lambda item: (-item[0], item[1]["name"]))
        return [_public_entry(entry, score) for score, entry in scored[:limit]], len(scored)

    # --- symbol lookup ------------------------------------------------------------------------

    def locate(self, spec: str) -> dict[str, Any]:
        """Resolve a symbol spec to one method/type, or raise GraphError listing candidates."""
        spec = spec.strip()
        location = LOCATION_RE.match(spec)
        if location:
            return self._locate_line(location.group("path").replace("\\", "/"), int(location.group("line")))
        if re.fullmatch(r"[\w<>`]+(\.[\w<>`]+)?", spec):
            type_name, _, member = spec.partition(".")
            rows = self.ctx.methods_named(type_name, member) if member else []
            if len(rows) == 1:
                return self._method_symbol(rows[0])
            if not member:
                types = self.ctx.types_named(type_name)
                if len(types) == 1:
                    return self._type_symbol(types[0])
                if types:
                    raise GraphError(_candidates("Several types match", [self._type_symbol(t) for t in types]))
            if rows:
                raise GraphError(_candidates("Several methods match", [self._method_symbol(r) for r in rows]))
        entries, _ = self.find_entries(spec, limit=5)
        exact = [entry for entry in entries if entry["score"] >= 3]
        clear_leader = entries and entries[0]["score"] >= 2 and (len(entries) == 1 or entries[1]["score"] < 2)
        chosen = exact[0] if len(exact) == 1 else entries[0] if not exact and (len(entries) == 1 or clear_leader) else None
        if chosen is not None:
            return self._method_symbol(self.ctx.method(self._entry_method(chosen)))
        if entries:
            raise GraphError(_candidates("Several entries match; pass one id", entries))
        raise GraphError("No indexed symbol or entry matches")

    def locate_frame(self, frame: Frame) -> dict[str, Any] | None:
        """Map one frame of an error text onto the indexed repository; None when this branch does not contain it."""
        parts = (frame.symbol or "").split(".")
        if frame.path and frame.line and (path := self._indexed_path(frame.path, parts[:-1])):
            try:
                return self._locate_line(path, frame.line)
            except GraphError:
                pass
        if len(parts) < 2:
            return None
        rows = self.ctx.methods_named(parts[-2], parts[-1])
        namespace = ".".join(parts[:-2])
        rows = [row for row in rows if self.ctx.type_by_id(row["type_id"])["namespace"] == namespace] or rows
        return self._method_symbol(rows[0]) if rows else None

    def _indexed_path(self, build_path: str, owner: list[str]) -> str | None:
        """The indexed file a build-time path points at: the longest common path suffix wins, then a file that
        declares the owner type (`Namespace.Type`, as parts) in that namespace. ponytail: files that still tie are
        not told apart."""
        type_name, namespace = (owner[-1], ".".join(owner[:-1])) if owner else (None, "")
        wanted = build_path.replace("\\", "/").casefold().split("/")

        def score(row: sqlite3.Row) -> tuple[int, bool, bool]:
            common = len(os.path.commonprefix([row["path"].casefold().split("/")[::-1], wanted[::-1]]))
            declared = [t for t in self.ctx.types_in_file(row["id"]) if t["name"] == type_name]
            return common, any(t["namespace"] == namespace for t in declared), bool(declared)

        files = self.ctx.files_named(wanted[-1])
        return max(files, key=score)["path"] if files else None

    def _entry_method(self, public_entry: dict[str, Any]) -> int:
        return next(e["_method"] for e in self.entries() if e["id"] == public_entry["id"])

    def _locate_line(self, path: str, line: int) -> dict[str, Any]:
        record = self.ctx.file_record(path)
        if record is None:
            raise GraphError("File is not indexed")
        containing = [m for m in self.ctx.methods_in_file(record["id"]) if m["start_line"] <= line <= m["end_line"]]
        if containing:
            return self._method_symbol(min(containing, key=lambda m: m["end_line"] - m["start_line"]))
        types = [t for t in self.ctx.types_in_file(record["id"]) if t["start_line"] <= line <= t["end_line"]]
        if types:
            return self._type_symbol(min(types, key=lambda t: t["end_line"] - t["start_line"]))
        raise GraphError("No indexed method or type at that line")

    def _method_symbol(self, method: sqlite3.Row) -> dict[str, Any]:
        return {"symbol": self.label(method), "kind": method["kind"], "path": self.ctx.file_path(method["file_id"]),
                "start_line": method["start_line"], "end_line": method["end_line"], "signature": method["signature"],
                "_method": method["id"]}

    def _type_symbol(self, type_row: sqlite3.Row) -> dict[str, Any]:
        return {"symbol": type_row["name"], "kind": type_row["kind"], "path": self.ctx.file_path(type_row["file_id"]),
                "start_line": type_row["start_line"], "end_line": type_row["end_line"],
                "signature": f"{type_row['kind']} {type_row['name']}", "_type": type_row["id"]}

    def methods_of_symbol(self, symbol: dict[str, Any]) -> list[int]:
        """The method of a located symbol, or every method of a located type (all parts of a partial type)."""
        if "_method" in symbol:
            return [symbol["_method"]]
        owner = self.ctx.type_by_id(symbol["_type"])
        return [method["id"] for part in self.ctx.types_named(owner["name"])
                if (part["namespace"], part["kind"]) == (owner["namespace"], owner["kind"])
                for method in self.ctx.methods_of(part["id"])]

    # --- outline ------------------------------------------------------------------------------

    def outline(self, path: str) -> list[str]:
        record = self.ctx.file_record(path)
        if record is None:
            raise GraphError("File is not indexed")
        lines = []
        methods = self.ctx.methods_in_file(record["id"])
        for type_row in self.ctx.types_in_file(record["id"]):
            route = f"  [Route {type_row['route']}]" if type_row["route"] else ""
            lines.append(f"{type_row['kind']} {type_row['name']}  L{type_row['start_line']}-{type_row['end_line']}{route}")
            for method in methods:
                if method["type_id"] == type_row["id"]:
                    http = f"  [{method['http_method']} {method['route'] or ''}]".rstrip() if method["http_method"] else ""
                    http = http + "]" if http and not http.endswith("]") else http
                    lines.append(f"  {method['signature']}  L{method['start_line']}-{method['end_line']}{http}")
        return lines

    # --- trace --------------------------------------------------------------------------------

    def label(self, method: sqlite3.Row) -> str:
        type_row = self.ctx.type_by_id(method["type_id"])
        if method["kind"] == "minimal_api":
            return method["name"]
        suffix = " (proto)" if method["kind"] == "rpc" else ""
        return f"{type_row['name']}.{method['name']}{suffix}"

    def location(self, method: sqlite3.Row) -> str:
        return f"{self.prefix}{self.ctx.file_path(method['file_id'])}:{method['start_line']}-{method['end_line']}"

    def trace(self, *method_ids: int, max_depth: int | None = None, include_external: bool = False,
              reverse: bool = False) -> tuple[list[str], dict[str, Any]]:
        """The call tree below the methods, or with `reverse` the tree of who calls them (entries are tagged `← name`).
        `stats["flow"]` lists the steps where the walk enters another service."""
        lines: list[str] = []
        stats: dict[str, Any] = {"nodes": 0, "external_calls": 0, "ambiguous_calls": 0, "truncated": False, "flow": [],
                                 "not_followed": []}
        expanded: set[tuple[Graph, int]] = set()
        limit = MAX_TRACE_DEPTH if max_depth is None else min(max_depth, MAX_TRACE_DEPTH)
        for method_id in method_ids:
            root = self.ctx.method(method_id)
            service = self.place(root)
            stats["nodes"] += 1
            stats["flow"].append((service, self.label(root), ""))
            text = f"{self.label(root)}  {self.location(root)}{self._entry_tag(root, reverse)}"
            if (self, root["id"]) in expanded:
                lines.append(f"{text}  ↺ see above")
                continue
            lines.append(text)
            self._walk(root, "", 0, {(self, root["id"])}, expanded, lines, stats, limit, include_external, reverse, service, "")
        return lines, stats

    def _step(self, stats: dict, parent: sqlite3.Row, target: Target, graph: Graph, call_lines: str, service: str | None,
              called_at: str) -> tuple[str | None, str]:
        """The service of a node and where it was called from; records a flow step when the service changes. An rpc
        declaration is not a place code runs in, so it keeps the service and the call site of its caller."""
        child = target.method
        at = called_at if parent["kind"] == "rpc" else f"{self.label(parent)} {call_lines}".rstrip()
        if child["kind"] == "rpc":
            return service, at
        entered = graph.place(child)
        if entered != service or parent["kind"] == "rpc":
            how = f"gRPC {self.label(parent).removesuffix(' (proto)')}" if parent["kind"] == "rpc" else \
                target.via if target.via.startswith(("MediatR", "HTTP", "message", "gRPC")) else ""
            step = (entered, graph.label(child), f"[{', '.join(filter(None, (how, at and f'called at {at}')))}]")
            if step not in stats["flow"]:
                stats["flow"].append(step)
        return entered, at

    def _walk(self, method: sqlite3.Row, prefix: str, depth: int, stack: set[tuple[Graph, int]],
              expanded: set[tuple[Graph, int]],
              lines: list[str], stats: dict, limit: int, include_external: bool, reverse: bool,
              service: str | None, called_at: str) -> None:
        expanded.add((self, method["id"]))
        children, externals = self.callers_of(method) if reverse else self.children(method)
        stats["external_calls"] += len(externals)
        rows: list[tuple[str, Target | None, bool, Graph]] = [(*child, self) for child in children]
        if reverse:
            rows += [(call_lines, target, False, graph) for call_lines, target, graph in self.remote_callers(method)]
        else:
            remote, lost = self.remote_children(method)
            rows += remote
            stats["not_followed"] += lost
        stats["ambiguous_calls"] += sum(ambiguous for _, _, ambiguous, _ in rows)
        first_external = len(rows)
        if include_external:
            rows.extend((f"L{call['line']}", None, False, self) for call in externals)
        elif externals:
            rows.append(("", None, False, self))
        for index, (call_lines, target, ambiguous, graph) in enumerate(rows):
            if len(lines) >= (MAX_CALLERS_LINES if reverse else MAX_TRACE_LINES):
                stats["truncated"] = True
                return
            last = index == len(rows) - 1
            branch = prefix + ("└─ " if last else "├─ ")
            head = f"{call_lines} " if call_lines else ""
            if target is None:
                if include_external and call_lines:
                    call = externals[index - first_external]
                    receiver = f"{call['receiver']}." if call["receiver"] else ""
                    lines.append(f"{branch}{head}{receiver}{call['name']}  ✗ external")
                else:
                    lines.append(f"{branch}(+{len(externals)} external calls)")
                continue
            child = target.method
            text = f"{branch}{head}{graph.label(child)}  {graph.location(child)}"
            if target.via:
                text += f"  [{target.via}]"
            if ambiguous:
                text += "  ? ambiguous"
            text += graph._entry_tag(child, reverse)
            entered, at = self._step(stats, method, target, graph, call_lines, service, called_at)
            if entered and entered != service:
                text += f"  {{{entered}}}"
            stats["nodes"] += 1
            node = (graph, child["id"])
            if node in stack:
                lines.append(f"{text}  ⟲ recursive")
            elif node in expanded:
                lines.append(f"{text}  ↺ see above")
            elif depth + 1 >= limit:
                lines.append(f"{text}  … depth limit")
            else:
                lines.append(text)
                graph._walk(child, prefix + ("   " if last else "│  "), depth + 1, stack | {node},
                           expanded, lines, stats, limit, include_external, reverse, entered, at)

    def callers_of(self, method: sqlite3.Row) -> tuple[list[tuple[str, Target, bool]], list[sqlite3.Row]]:
        """Callers in the shape of `children`, so one walker serves both directions. Memoised per index generation."""
        key = ("callers", method["id"])
        if key not in self.ctx.shared:
            rows = sorted(self._resolver(method).callers(method),
                          key=lambda c: (self.ctx.file_path(c.method["file_id"]), c.method["start_line"]))
            self.ctx.shared[key] = [(",".join(f"L{n}" for n in c.lines), Target(c.method, c.via), False) for c in rows]
        return self.ctx.shared[key], []

    def affected_entries(self, method_id: int) -> tuple[list[str], bool]:
        """Entry points (routes, rpcs, requests) that reach a method through any chain of callers, and whether the
        search stopped early (after MAX_AFFECTED_NODES methods)."""
        impact = self.impact([method_id])
        return sorted({name for name, _ in impact.entries}), impact.partial

    def impact(self, method_ids: list[int]) -> Impact:
        """Everything that reaches the methods through any chain of callers, breadth first so the nearest comes first.
        A caller in a linked repository continues there, so a node is a method of one graph."""
        result = Impact()
        queue: list[tuple[Graph, int]] = [(self, method_id) for method_id in method_ids]
        start, seen, entries, unverified, unknown_urls = set(queue), set(queue), {}, {}, {}
        direct: dict[tuple[Graph, int], str | None] = {}
        routed: dict[Graph, None] = {}  # graphs in which an HTTP route is reached
        for node in queue:
            if len(seen) >= MAX_AFFECTED_NODES:
                result.partial = True
                break
            graph, current = node
            method = graph.ctx.method(current)
            names = graph._entry_names().get(current, ())
            callers = [(graph, target.method) for _, target, _ in graph.callers_of(method)[0]]
            callers += [(other, target.method) for _, target, other in graph.remote_callers(method)]
            for other, caller in callers:
                key = (other, caller["id"])
                if node in start and key not in start and not is_test_path(other.ctx.file_path(caller["file_id"])):
                    direct[key] = other.place(caller)
                if key not in seen:
                    seen.add(key)
                    queue.append(key)
            if is_test_path(graph.ctx.file_path(method["file_id"])):
                result.tests += 1
                continue
            for name in names:
                entries[(graph.prefix + name, graph.place(method))] = None
            if names and method["http_method"]:
                routed[graph] = None
            if names or method["kind"] == "rpc":
                continue  # called by a framework or a remote client, not by its name
            unverified.update(dict.fromkeys(graph._unverified(method)))
            if not callers:
                result.roots.append((graph.prefix + graph.label(method), graph._framework_base(method)))
        for graph in routed:
            for user in [graph, *graph.links.above(graph)]:
                unknown_urls.update(dict.fromkeys(user._unknown_urls()))
        result.entries = sorted(entries, key=lambda entry: (entry[1] or "", entry[0]))
        result.unverified, result.unknown_urls = list(unverified), list(unknown_urls)
        result.direct_callers, result.direct_services = len(direct), len(set(direct.values()))
        result.unreadable = list(self.links.unreadable)
        return result

    def _site(self, call: sqlite3.Row) -> str:
        return f"{self.prefix}{self.ctx.file_path(self.ctx.method(call['method_id'])['file_id'])}:{call['line']}"

    def _unverified(self, method: sqlite3.Row) -> list[str]:
        key = ("unverified", method["id"])
        if key not in self.ctx.shared:
            self.ctx.shared[key] = self._resolver(method).unverified(method)
        return [self._site(call) for call in self.ctx.shared[key]]

    def _unknown_urls(self) -> list[str]:
        if "unknown_urls" not in self.ctx.shared:
            self.ctx.shared["unknown_urls"] = [call for resolver in self._resolvers() for call in resolver.unknown_urls()]
        return [self._site(call) for call in self.ctx.shared["unknown_urls"]]

    # --- linked repositories --------------------------------------------------------------------

    def place(self, method: sqlite3.Row) -> str | None:
        """The service a method runs in, with the project alias when it is in a linked repository."""
        return f"{self.prefix}{self.service_of(self.ctx.file_path(method['file_id'])) or ''}".rstrip(":") or None

    def _resolvers(self) -> list[Resolver]:
        return [pack.resolver(self.ctx) for pack in languages.REGISTRY.values()]

    def remote_children(self, method: sqlite3.Row) -> tuple[list[tuple[str, Target, bool, Graph]], list[str]]:
        """What the outgoing calls of a method reach in the linked repositories, and the calls nothing there receives."""
        found, lost = [], []
        for out in self._resolver(method).outgoing(method):
            targets = [(target, graph) for graph in self.links.below(self) for resolver in graph._resolvers()
                       for target in resolver.receivers(out.kind, out.detail)]
            ambiguous = len(targets) > 1 and out.kind != "message"
            line = "" if method["kind"] == "rpc" else f"L{out.line}"
            found += [(line, target, ambiguous, graph) for target, graph in targets]
            if not targets and out.text:
                lost.append(f"{out.text} at {self.prefix}{self.label(method)} L{out.line}")
        return found, lost

    def remote_callers(self, method: sqlite3.Row) -> list[tuple[str, Target, Graph]]:
        """The methods of repositories linked to this one that call an entry point (or an rpc declaration) of it."""
        if not self.links.is_linked(self) or method["kind"] != "rpc" and not self.ctx.entries_of(method["id"]):
            return []
        remote = {row["kind"].rstrip("?"): row["detail"] for row in self.ctx.entries_of(method["id"])}
        if method["kind"] == "rpc":
            remote = {"grpc": self.ctx.type_by_id(method["type_id"])["name"]}
        elif remote.get("grpc") and self.ctx.proto_rpc(remote["grpc"], method["name"]):
            del remote["grpc"]  # its declaration, the next node up, has the callers
        if not remote.keys() & {"http", "message", "grpc"}:
            return []
        found = []
        for graph in self.links.above(self):
            for resolver in graph._resolvers():
                for kind in remote.keys() & {"http", "message"}:
                    found += [(f"L{out.line}", Target(sender, f"HTTP {out.detail}" if kind == "http" else out.text), graph)
                              for sender, out in resolver.senders(kind) if method["id"] in self._received(kind, out.detail)]
                if remote.get("grpc"):
                    found += [(",".join(f"L{n}" for n in c.lines), Target(c.method, c.via), graph)
                              for c in resolver.grpc_clients(remote["grpc"], method["name"])]
        return found

    def _received(self, kind: str, detail: str) -> set[int]:
        key = ("received", kind, detail)
        if key not in self.ctx.shared:
            self.ctx.shared[key] = {t.method["id"] for r in self._resolvers() for t in r.receivers(kind, detail)}
        return self.ctx.shared[key]

    def _framework_base(self, method: sqlite3.Row) -> str:
        """The base types that are not in the repository: what probably runs a method nothing here calls."""
        return ", ".join(f"{base['base_simple']}<{base['base_args']}>" if base["base_args"] else base["base_simple"]
                         for base in self.ctx.bases(method["type_id"]) if not self.ctx.types_named(base["base_simple"]))

    def relations(self, method_id: int) -> dict[str, Any]:
        """Callers and callees one level deep, for `read_symbol(relations=true)`."""
        method = self.ctx.method(method_id)

        def describe(rows: list[tuple[str, Target, bool]]) -> list[dict[str, Any]]:
            return [{"symbol": self.label(t.method), "at": self.location(t.method), "via": t.via, "lines": lines}
                    for lines, t, _ in rows[:MAX_RELATIONS]]

        callees, _ = self.children(method)
        callers, _ = self.callers_of(method)
        return {"callers": describe(callers), "callees": describe(callees),
                "relations_truncated": max(len(callers), len(callees)) > MAX_RELATIONS}

    def _entry_names(self) -> dict[int, list[str]]:
        if "entry_names" not in self.ctx.shared:
            names: dict[int, list[str]] = {}
            for entry in self.entries():
                names.setdefault(entry["_method"], []).append(entry["name"])
            self.ctx.shared["entry_names"] = names
        return self.ctx.shared["entry_names"]

    def _entry_tag(self, method: sqlite3.Row, reverse: bool) -> str:
        names = self._entry_names().get(method["id"]) if reverse else None
        return f"  ← {', '.join(names)}" if names else ""

    def children(self, method: sqlite3.Row) -> tuple[list[tuple[str, Target, bool]], list[sqlite3.Row]]:
        if method["kind"] == "rpc":
            return [("", target, False) for target in self._resolver(method).rpc_implementations(method)], []
        resolver = self._resolver(method)
        grouped: dict[int, tuple[list[int], Target, bool]] = {}
        externals = []
        for call in self.ctx.calls(method["id"]):
            targets = resolver.resolve(method, call)
            if not targets:
                if call["kind"] == "call":
                    externals.append(call)
                continue
            alternatives = sum(not target.via.startswith("message") for target in targets)  # every consumer gets a message
            for target in targets:
                if call["kind"] == "new" and not self.ctx.calls(target.method["id"]):
                    continue  # a constructor that only assigns fields says nothing about the flow
                entry = grouped.setdefault(target.method["id"], (
                    [], target, alternatives > 1 and not target.via.startswith("message")))
                if call["line"] not in entry[0]:
                    entry[0].append(call["line"])
        children = [(",".join(f"L{n}" for n in call_lines), target, ambiguous)
                    for call_lines, target, ambiguous in grouped.values()]
        return children, externals


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def _public_entry(entry: dict[str, Any], score: float) -> dict[str, Any]:
    public = {key: value for key, value in entry.items() if not key.startswith("_")}
    public["score"] = round(score, 2)
    return public


def _candidates(message: str, items: list[dict[str, Any]]) -> str:
    listed = "; ".join(
        "{} @ {}".format(item.get("name") or item.get("symbol"),
                         item.get("id") or "{}:{}".format(item["path"], item["start_line"]))
        for item in items[:10]
    )
    return f"{message}: {listed}"
