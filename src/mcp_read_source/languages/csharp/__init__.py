"""C# / .NET language pack (also parses `.proto` files, where gRPC services are declared, and `.csproj` files, the services)."""
from __future__ import annotations

from typing import Any

from mcp_read_source.languages.base import LanguagePack
from mcp_read_source.languages.csharp.csproj import parse_csproj
from mcp_read_source.languages.csharp.parser import parse_csharp
from mcp_read_source.languages.csharp.resolve import Resolver
from mcp_read_source.languages.csharp.stacktrace import parse_frames
from mcp_read_source.languages.proto import parse_proto


def parse(relative: str, data: bytes) -> dict[str, Any]:
    if relative.endswith(".proto"):
        return parse_proto(data.decode("utf-8"))
    if relative.endswith(".csproj"):
        return parse_csproj(relative, data)
    return parse_csharp(data)


PACK = LanguagePack("csharp", (".cs", ".proto", ".csproj"), ("cs", "proto", "csproj"), parse, Resolver, parse_frames)
