"""Turn one file into per-file facts for the ai-context store.

Facts only describe what the file itself declares; cross-file resolution happens at query time.
The work is done by the language pack that owns the file's extension (`languages/`); every pack's
`parse` is pure, so batches can run in worker processes.
"""
from __future__ import annotations

from typing import Any

from mcp_read_source import languages


PARSER_VERSION = "2"


def parse_file(relative: str, data: bytes) -> dict[str, Any]:
    return languages.pack_for_path(relative).parse(relative, data)
