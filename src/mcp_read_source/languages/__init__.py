"""Registry of language packs. To add a language, create a pack (see `base.LanguagePack`) and list it here."""
from __future__ import annotations

from mcp_read_source.languages.base import LanguagePack
from mcp_read_source.languages.csharp import PACK as CSHARP


REGISTRY: dict[str, LanguagePack] = {pack.name: pack for pack in (CSHARP,)}


class UnknownLanguage(ValueError):
    """A project config names a language no pack implements."""


def select(names: list[str] | tuple[str, ...] | None) -> tuple[LanguagePack, ...]:
    """The packs a project uses: the named ones, or every registered pack when none are named."""
    if names is None:
        return tuple(REGISTRY.values())
    unknown = [name for name in names if name not in REGISTRY]
    if unknown:
        raise UnknownLanguage(f"Unknown language '{unknown[0]}'; available: {', '.join(sorted(REGISTRY))}")
    return tuple(REGISTRY[name] for name in dict.fromkeys(names))


def suffixes(packs: tuple[LanguagePack, ...]) -> tuple[str, ...]:
    return tuple(suffix for pack in packs for suffix in pack.suffixes)


def pack_for_path(relative: str) -> LanguagePack:
    for pack in REGISTRY.values():
        if relative.endswith(pack.suffixes):
            return pack
    raise UnknownLanguage("No language pack handles this file")


def pack_for_lang(lang: str) -> LanguagePack | None:
    return next((pack for pack in REGISTRY.values() if lang in pack.langs), None)
