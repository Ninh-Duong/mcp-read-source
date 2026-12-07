"""Frames of a .NET error text: stack traces, OpenTelemetry code attributes, `File.cs:100`, `Ns.Type.Method`.

Pure: text in, frames out. A frame carries what the text says (a qualified symbol, a build-time path, a line);
mapping it to the indexed repository is language-neutral and lives in `graph.py`.
"""
from __future__ import annotations

import re

from mcp_read_source.languages.base import Frame


MAX_FRAMES = 50
_AT = re.compile(r"^\s*at\s+(?P<symbol>[^\s(]+)(?:\(.*?\))?(?:\s+in\s+(?P<where>.+?))?\s*$")
_FILE_LINE = re.compile(r"(?P<path>[\w./\\:$@-]*?[\w$-]+\.cs)\s*(?:[:(,]|\s)\s*(?:line\s*)?(?P<line>\d+)", re.IGNORECASE)
_OTEL = re.compile(r"code\.(?P<key>filepath|lineno)[\s\"':=]+(?P<value>[^\s\"',}]+)", re.IGNORECASE)
_SYMBOL = re.compile(r"^[A-Za-z_][\w`]*(\.[A-Za-z_<>][\w`<>|]*)+$")
_COMPILER_GENERATED = re.compile(r"^<(?P<name>\w+)>(?P<kind>\w)__")


def parse_frames(text: str) -> list[Frame]:
    frames: list[Frame] = []
    otel = {match["key"].lower(): match["value"] for match in _OTEL.finditer(text)}
    if "filepath" in otel and otel.get("lineno", "").isdigit():
        frames.append(Frame(None, otel["filepath"], int(otel["lineno"])))
    for raw in text.splitlines():
        if len(frames) >= MAX_FRAMES:
            break
        at, found = _AT.match(raw), None
        if at:
            where = _FILE_LINE.search(at["where"] or "")
            found = Frame(_normalize(at["symbol"]), where["path"].strip() if where else None,
                          int(where["line"]) if where else None)
        elif (where := _FILE_LINE.search(raw)) and "code." not in raw:
            found = Frame(None, where["path"].strip(), int(where["line"]))
        elif _SYMBOL.match(raw.strip()):
            found = Frame(_normalize(raw.strip()), None, None)
        if found:
            frames.append(found)
    return frames


def _normalize(symbol: str) -> str:
    """`Ns.Type.<Get>d__5.MoveNext` and `Ns.Type.<>c__DisplayClass1_0.<Get>b__0` both become `Ns.Type.Get`."""
    parts: list[str] = []
    skip_next = False
    for part in re.sub(r"`\d+|\[\[.*", "", symbol).split("."):
        generated = _COMPILER_GENERATED.match(part)
        if skip_next or part.startswith("<>"):
            skip_next = False
        elif generated:
            parts.append(generated["name"])
            skip_next = generated["kind"] == "d"  # the state machine's MoveNext
        else:
            parts.append(part)
    return ".".join(parts)
