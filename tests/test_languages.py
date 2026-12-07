from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_index import write_repo


def parse_foo(relative: str, data: bytes) -> dict:
    method = {
        "name": "Run", "kind": "method", "params": 0, "required": 0, "variadic": 0, "extension": 0,
        "override": 0, "signature": "run()", "start": 1, "end": 1, "http": None, "route": None,
        "calls": [], "entries": [],
    }
    widget = {"name": "Widget", "namespace": "", "kind": "class", "start": 1, "end": 1, "route": None,
              "bases": [], "members": [], "methods": [method]}
    return {"lang": "foo", "line_count": 1, "usings": [], "types": [widget], "registrations": []}


class LanguagePackTest(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_read_source import languages
        from mcp_read_source.languages.base import LanguagePack

        self.languages = languages
        self.temp = Path(tempfile.mkdtemp())
        self.root = self.temp / "repo"
        write_repo(self.root)
        (self.root / "src" / "widget.foo").write_text("widget", encoding="utf-8")
        foo = LanguagePack("foo", (".foo",), ("foo",), parse_foo)
        patcher = patch.dict(languages.REGISTRY, {"foo": foo})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.readers: list = []

    def tearDown(self) -> None:
        for reader in self.readers:
            reader.store.close()
        shutil.rmtree(self.temp)

    def reader(self, names: list[str] | None):
        from mcp_read_source.server import SourceReader

        spec = {"path": self.root, **({"languages": names} if names is not None else {})}
        reader = SourceReader({"shop": spec}, context_dir=self.temp / "ai-context")
        self.readers.append(reader)
        return reader

    def test_a_registered_pack_indexes_its_files_and_changing_languages_resets_the_index(self) -> None:
        from mcp_read_source.graph import GraphError

        only_csharp = self.reader(["csharp"])
        self.assertEqual(only_csharp.index("shop")["files_seen"], 8)
        with self.assertRaises(GraphError):
            only_csharp.outline("shop", "src/widget.foo")

        both = self.reader(["csharp", "foo"])
        self.assertEqual(both.index("shop")["files_seen"], 9)
        self.assertIn("class Widget", both.outline("shop", "src/widget.foo"))

        default = self.reader(None)
        self.assertEqual(default.check_connection()["languages"], {"shop": ["csharp", "foo"]})
        self.assertEqual(default.index("shop")["ai_context"], "cached (no scan)")

        self.readers[0].store.close()
        back = self.reader(["csharp"])
        self.assertEqual(back.index("shop")["files_seen"], 8)

    def test_a_parse_only_pack_still_answers_every_tool_without_call_edges(self) -> None:
        reader = self.reader(["foo"])
        self.assertIn("Widget.Run  src/widget.foo:1-1", reader.trace("shop", "Widget.Run"))
        self.assertNotIn("└─", reader.trace("shop", "Widget.Run"))
        self.assertIn("affected entries: none", reader.callers("shop", "Widget.Run"))
        self.assertEqual(reader.read_symbol("shop", "Widget.Run", relations=True)["callers"], [])
        self.assertEqual(reader.map("shop").splitlines()[1], "services: 0 | entries: http 0, grpc 0, mediatr 0")

    def test_check_connection_reports_languages_without_paths(self) -> None:
        result = self.reader(["csharp"]).check_connection()
        self.assertEqual(result, {"configured_projects": ["shop"], "languages": {"shop": ["csharp"]}})
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_unknown_language_is_rejected_with_the_available_ones(self) -> None:
        from mcp_read_source.server import SourceReadError

        with self.assertRaises(SourceReadError) as caught:
            self.reader(["cobol"])
        self.assertIn("Unknown language 'cobol'", str(caught.exception))
        self.assertIn("csharp", str(caught.exception))


class ProjectConfigTest(unittest.TestCase):
    def load(self, content: dict) -> dict:
        from mcp_read_source.server import load_projects

        temporary = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temporary)
        private = temporary / "config" / "private"
        private.mkdir(parents=True)
        path = private / "projects.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        with patch("mcp_read_source.server.ROOT", temporary):
            return load_projects(path)

    def test_version_2_accepts_paths_and_objects_with_languages(self) -> None:
        loaded = self.load({"version": 2, "projects": {
            "old": "D:/a", "new": {"path": "D:/b", "languages": ["csharp"]}, "plain": {"path": "D:/c"}}})
        self.assertEqual(loaded["old"], Path("D:/a"))
        self.assertEqual(loaded["new"], {"path": Path("D:/b"), "languages": ["csharp"]})
        self.assertEqual(loaded["plain"], {"path": Path("D:/c")})

    def test_invalid_entries_are_rejected(self) -> None:
        from mcp_read_source.server import SourceReadError

        for content in (
            {"version": 1, "projects": {"a": {"path": "D:/a"}}},
            {"version": 2, "projects": {"a": {"languages": ["csharp"]}}},
            {"version": 2, "projects": {"a": {"path": "D:/a", "languages": "csharp"}}},
            {"version": 3, "projects": {}},
        ):
            with self.subTest(content=content), self.assertRaises(SourceReadError):
                self.load(content)


if __name__ == "__main__":
    unittest.main()
