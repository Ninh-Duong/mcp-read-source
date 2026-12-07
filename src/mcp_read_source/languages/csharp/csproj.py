"""A .NET project file (`.csproj`) as a service: name, kind, target and what it references.

Pure: bytes in, facts out. The XML is data from the repository, so documents that declare a DTD or entities
(entity-expansion attacks) are rejected instead of parsed.
"""
from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
from typing import Any


_VALUES = ("AssemblyName", "RootNamespace", "TargetFramework", "TargetFrameworks", "OutputType")


def parse_csproj(relative: str, data: bytes) -> dict[str, Any]:
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("DTDs are not allowed")
    root = ET.fromstring(data)
    directory = posixpath.dirname(relative)
    values: dict[str, str] = {}
    refs: set[str] = set()
    packages: set[str] = set()
    for element in root.iter():
        tag, include = element.tag.rpartition("}")[2], (element.get("Include") or "").strip()
        if tag in _VALUES and element.text and element.text.strip():
            values.setdefault(tag, element.text.strip())
        elif tag == "ProjectReference" and include:
            refs.add(posixpath.normpath(posixpath.join(directory, include.replace("\\", "/"))))
        elif tag == "PackageReference" and include:
            packages.add(include)
    stem = posixpath.basename(relative).removesuffix(".csproj")
    sdk = root.get("Sdk", "")
    kind = "web" if "Web" in sdk else "worker" if "Worker" in sdk else \
        "exe" if values.get("OutputType", "").lower() in ("exe", "winexe") else "lib"
    return {
        "lang": "csproj", "line_count": data.count(b"\n") + 1, "usings": [], "types": [], "registrations": [],
        "service": (values.get("AssemblyName", stem), directory, kind, values.get("RootNamespace", stem),
                    values.get("TargetFramework") or values.get("TargetFrameworks", ""),
                    "\n".join(sorted(refs)), "\n".join(sorted(packages))),
    }
