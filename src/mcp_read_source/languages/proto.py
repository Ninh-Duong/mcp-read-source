"""`.proto` facts (services and rpcs) by regex. Shared by every language pack that speaks gRPC."""
from __future__ import annotations

import re
from typing import Any


_PROTO_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_PROTO_BLOCK = re.compile(r"\b(service|message)\s+(\w+)\s*\{")
_PROTO_RPC = re.compile(
    r"\brpc\s+(\w+)\s*\(\s*(stream\s+)?([\w.]+)\s*\)\s*returns\s*\(\s*(stream\s+)?([\w.]+)\s*\)"
)


def parse_proto(text: str) -> dict[str, Any]:
    clean = _PROTO_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
    facts: dict[str, Any] = {
        "lang": "proto", "line_count": text.count("\n") + (0 if text.endswith("\n") else 1),
        "usings": [], "types": [], "registrations": [],
    }
    package = re.search(r"\bpackage\s+([\w.]+)\s*;", clean)
    namespace = package.group(1) if package else ""
    for match in _PROTO_BLOCK.finditer(clean):
        end = _closing_brace(clean, match.end() - 1)
        kind, name = match.group(1), match.group(2)
        record = {
            "name": name, "namespace": namespace, "kind": f"proto_{kind}",
            "start": clean.count("\n", 0, match.start()) + 1, "end": clean.count("\n", 0, end) + 1,
            "route": None, "bases": [], "members": [], "methods": [],
        }
        if kind == "service":
            for rpc in _PROTO_RPC.finditer(clean, match.end(), end):
                line = clean.count("\n", 0, rpc.start()) + 1
                request = ("stream " if rpc.group(2) else "") + rpc.group(3)
                response = ("stream " if rpc.group(4) else "") + rpc.group(5)
                record["methods"].append({
                    "name": rpc.group(1), "kind": "rpc", "params": 1, "required": 1, "variadic": 0,
                    "extension": 0, "override": 0, "signature": f"rpc {rpc.group(1)}({request}) returns ({response})",
                    "start": line, "end": clean.count("\n", 0, rpc.end()) + 1,
                    "http": None, "route": None, "calls": [], "entries": [],
                })
        facts["types"].append(record)
    return facts


def _closing_brace(text: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return len(text) - 1
