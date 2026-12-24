from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path

from mcp import Client

from test_index import write_repo


class BatonProtocolTest(unittest.TestCase):
    """The batonworks child protocol (baton.py): manifest, health, fetch, and the envelope with file evidence."""

    def setUp(self) -> None:
        from mcp_read_source.server import SourceReader

        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.root = self.temp / "repo"
        write_repo(self.root)
        self.reader = SourceReader({"shop": self.root}, context_dir=self.temp / "ai-context")
        self.addCleanup(self.reader.store.close)

    def calls(self, *calls: tuple[str, dict]) -> tuple[dict, list]:
        """The listed tools by name and each call's result, through a real MCP client in memory."""
        from mcp_read_source.server import create_server

        async def run() -> tuple[dict, list]:
            async with Client(create_server(self.reader)) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                return tools, [await client.call_tool(name, arguments) for name, arguments in calls]

        return asyncio.run(run())

    def test_the_manifest_describes_every_tool_and_agrees_with_the_annotations(self) -> None:
        from mcp_read_source import baton

        tools, (described,) = self.calls(("baton_describe", {}))
        self.assertEqual(described.structured_content["tools"], baton.MEANINGS)
        for name, meaning in baton.MEANINGS.items():
            self.assertEqual(tools[name].annotations.read_only_hint, "writes" not in meaning, name)

    def test_every_tool_declares_its_access_and_env_picks_a_branch(self) -> None:
        tools, (described,) = self.calls(("baton_describe", {}))
        self.assertEqual(described.structured_content["protocol"], "1.1")
        for name, meaning in described.structured_content["tools"].items():
            self.assertEqual(meaning.get("access"), "read", name)
            takes_env = "env" in tools[name].input_schema["properties"]
            self.assertEqual(meaning.get("entities", {}).get("env"), "branch" if takes_env else None, name)

    def test_reads_carry_file_evidence_and_errors_their_kind(self) -> None:
        _, (search, callers, unknown, missing, page) = self.calls(
            ("source__search", {"project": "shop", "query": "Load", "mode": "text"}),
            ("source__callers", {"project": "shop", "symbol": "SqlItemRepository.Load"}),
            ("source__read", {"project": "nowhere", "path": "a.cs"}),
            ("source__read", {"project": "shop", "path": "src/none.cs"}),
            ("baton_fetch", {"ref": "r-1"}),
        )
        self.assertEqual(search.structured_content["status"], "ok")
        refs = [item["ref"] for item in search.structured_content["evidence"]]
        self.assertTrue(refs and all(ref.startswith("shop:src/") for ref in refs), refs)
        self.assertIn("shop:src/Api/AcbController.cs:12-18", [item["ref"] for item in callers.structured_content["evidence"]])
        self.assertNotIn(str(self.root), str(callers.structured_content), "aliases and relative paths only")
        self.assertEqual([unknown.is_error, unknown.structured_content["error"]["kind"]], [True, "invalid_input"])
        self.assertEqual(missing.structured_content["error"]["kind"], "not_found")
        self.assertEqual([page.is_error, page.structured_content["error"]["kind"]], [True, "not_found"])

    def test_health_names_only_whether_projects_are_registered(self) -> None:
        from mcp_read_source import baton

        _, (health,) = self.calls(("baton_health", {"check": "connection"}))
        self.assertEqual(health.structured_content["groups"], {"source_projects": "local"})
        self.assertEqual(baton.health({})["status"], "not_configured")
        self.assertEqual(baton.error_kind("ai-context is busy; try again", "invalid_input"), "upstream")


if __name__ == "__main__":
    unittest.main()
