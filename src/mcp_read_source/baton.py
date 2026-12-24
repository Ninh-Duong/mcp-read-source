"""The Batonworks Child Protocol v1 (batonworks docs/child-protocol.md): the result envelope and the three tools only
the Hub calls. `baton_describe` returns the manifest (what each tool means), `baton_health` the settings report,
`baton_fetch` the next page of a cut result. They read no source and no ai-context, so they skip the gate.

When a tool is added, renamed or changes kind or access, update MEANINGS in the same change (batonworks checks it with
scripts/check_child.py). Evidence refs are `<project>:<relative path>[:start[-end]]`, never absolute paths.
"""
from __future__ import annotations

import json
import re
from typing import Any

from mcp.types import CallToolResult, TextContent, Tool

RESULT = "batonworks.result/v1"
MAX_EVIDENCE = 50

# What each tool means to the Hub: kind, access, capability, entities, scope, evidence, unlocks and writes.
MEANINGS: dict[str, dict[str, Any]] = {
    "source__check_connection": {
        "kind": "check",
        "access": "read",
        "capability": "code.check"
    },
    "source__index": {
        "kind": "list",
        "access": "read",
        "capability": "code.index",
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        }
    },
    "source__find_entry": {
        "kind": "search",
        "access": "read",
        "capability": "code.find_entry",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ],
            "nonempty": [
                "query"
            ]
        }
    },
    "source__trace": {
        "kind": "read",
        "access": "read",
        "capability": "code.trace",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        }
    },
    "source__outline": {
        "kind": "read",
        "access": "read",
        "capability": "code.outline",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project",
            "path": "file_path"
        },
        "scope": {
            "bind": [
                "project"
            ],
            "path_gate": "path"
        }
    },
    "source__read_symbol": {
        "kind": "read",
        "access": "read",
        "capability": "code.read_symbol",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        }
    },
    "source__search": {
        "kind": "search",
        "access": "read",
        "capability": "code.search",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project",
            "glob": "glob"
        },
        "scope": {
            "bind": [
                "project"
            ],
            "nonempty": [
                "query"
            ],
            "bind_if_planned": [
                "glob"
            ]
        }
    },
    "source__read": {
        "kind": "read",
        "access": "read",
        "capability": "code.read",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project",
            "path": "file_path"
        },
        "scope": {
            "bind": [
                "project"
            ],
            "path_gate": "path"
        }
    },
    "source__map": {
        "kind": "list",
        "access": "read",
        "capability": "code.map",
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        }
    },
    "source__locate": {
        "kind": "search",
        "access": "read",
        "capability": "code.locate",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        }
    },
    "source__callers": {
        "kind": "read",
        "access": "read",
        "capability": "code.callers",
        "evidence": [
            "file"
        ],
        "entities": {
            "env": "branch",
            "project": "project"
        },
        "scope": {
            "bind": [
                "project"
            ]
        },
        "unlocks": "file_path"
    }
}

# A node of a text tree (trace, callers) ends with `path:start-end`.
_TREE_NODE = re.compile(r"(?:^|\s)([^\s:]+):(\d+)-(\d+)(?=\s|$)", re.M)

# error.kind by the first phrase the message contains; else the caller's default for the error's class.
_KINDS = (
    (re.compile(r"key is unavailable|source config|config entry|config must", re.I), "not_configured"),
    (re.compile(r"not found|does not exist|no indexed|is not indexed|no application frame", re.I), "not_found"),
    (re.compile(r"busy|could not be saved|unavailable", re.I), "upstream"),
)


def error_kind(message: str, default: str) -> str:
    return next((kind for pattern, kind in _KINDS if pattern.search(message)), default)


def _paths(value: Any):
    if isinstance(value, dict):
        path = value.get("path")
        if isinstance(path, str):
            line, end = value.get("line") or value.get("start_line"), value.get("end_line")
            yield path + (f":{line}" if line else "") + (f"-{end}" if line and end else "")
        for item in value.values():
            yield from _paths(item)
    elif isinstance(value, list):
        for item in value:
            yield from _paths(item)


def evidence(project: Any, result: Any) -> list[dict[str, str]]:
    """The files a result names, as `file` evidence: JSON `path` fields, or the `path:start-end` nodes of a text tree."""
    found = (f"{p}:{a}-{b}" for p, a, b in _TREE_NODE.findall(result)) if isinstance(result, str) else _paths(result)
    refs = list(dict.fromkeys(found))[:MAX_EVIDENCE]
    return [{"id": f"F{i}", "type": "file", "ref": f"{project}:{ref}"[:1024]} for i, ref in enumerate(refs, start=1)]


def success(name: str, arguments: dict[str, Any], result: Any, text: str) -> CallToolResult:
    """A tool's result with the envelope: `partial` when it was cut, `file` evidence when the manifest declares it."""
    cut = result.get("truncated") if isinstance(result, dict) else "TRUNCATED" in result
    envelope: dict[str, Any] = {"schema": RESULT, "status": "partial" if cut else "ok"}
    if "file" in MEANINGS.get(name, {}).get("evidence", ()):
        envelope["evidence"] = evidence(arguments.get("project"), result)
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=envelope)


def failure(text: str, default_kind: str) -> CallToolResult:
    error = {"kind": error_kind(text, default_kind), "message": text[:2000]}
    envelope = {"schema": RESULT, "status": "error", "error": error}
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=envelope, is_error=True)


def structured(data: dict[str, Any], is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))], structured_content=data, is_error=is_error)


def health(projects: dict[str, Any]) -> dict[str, Any]:
    """The source projects come only from config/private/projects.json: `local` when one is registered, else `unset`."""
    source = "local" if projects else "unset"
    return {"schema": "batonworks.health/v1", "status": "ok" if projects else "not_configured",
            "groups": {"source_projects": source}, "upstream": "skipped"}


NAMES = frozenset(("baton_describe", "baton_health", "baton_fetch"))
_LOCAL = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
TOOLS = [
    Tool(name="baton_describe", description="For batonworks only: the manifest that says what each tool of this server means.",
         inputSchema={"type": "object", "properties": {}, "additionalProperties": False}, annotations=_LOCAL),
    Tool(name="baton_health", description="For batonworks only: whether source projects are registered (names only, no paths).",
         inputSchema={"type": "object", "properties": {"check": {"type": "string", "enum": ["config", "connection"],
                     "description": "config or connection; both read only the project config, never a source root."}},
                     "required": ["check"], "additionalProperties": False}, annotations=_LOCAL),
    Tool(name="baton_fetch", description="For batonworks only: the next page of a cut result. This server pages with "
         "start_line and limit instead, so every ref is not_found.",
         inputSchema={"type": "object", "properties": {"ref": {"type": "string", "minLength": 1}, "cursor": {"type": "string"}},
                     "required": ["ref"], "additionalProperties": False}, annotations=_LOCAL),
]


def call(name: str, arguments: dict[str, Any], projects: dict[str, Any]) -> CallToolResult:
    if name == "baton_describe":
        return structured({"schema": "batonworks.describe/v1", "protocol": "1.1", "domain": "source", "tools": MEANINGS})
    if name == "baton_health":
        return structured(health(projects))
    ref = str(arguments.get("ref", ""))[:64]
    return structured({"schema": RESULT, "status": "error", "error": {"kind": "not_found", "message": f"No result page '{ref}'"}}, True)
