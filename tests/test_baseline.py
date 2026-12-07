"""Golden output of trace/find_entry/outline/search on the shared fixture.

Guards refactors (feature 001, SC-005): the output must not change unless a change is intended.
Regenerate with `UPDATE_BASELINE=1 uv run --locked python -m unittest tests.test_baseline`
(from the repository root) and review the diff of tests/baseline/fixture.txt.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from test_index import FILES, write_repo


GOLDEN = Path(__file__).parent / "baseline" / "fixture.txt"
TRACES = ["GET /api/Acb/{id}", "CoreProto.GetItem", "RefreshAcbHandler.Handle", "GET /health"]
QUERIES = ["acb", "GET /api/Acb/{id}", "AcbControler.Get", "GetItem", "RefreshAcbCommand", "health"]
SEARCHES = ["Get", "Acb", "IItemRepository"]


def render(reader) -> str:
    out: list[str] = []
    for entry in TRACES:
        out += [f"## trace {entry}", *reader.trace("shop", entry, include_external=True).splitlines()[1:], ""]
    for query in QUERIES:
        out += [f"## find_entry {query}", json.dumps(reader.find_entry("shop", query)["matches"], indent=1), ""]
    for path in sorted(p for p in FILES if p.endswith((".cs", ".proto")) and "/obj/" not in p
                       and "Migrations" not in p):
        out += [f"## outline {path}", reader.outline("shop", path), ""]
    for query in SEARCHES:
        found = reader.search("shop", query, mode="symbol")
        out += [f"## search {query}", json.dumps(found["matches"], indent=1), ""]
    return "\n".join(out)


class BaselineTest(unittest.TestCase):
    def test_output_matches_golden(self) -> None:
        from mcp_read_source.server import SourceReader

        temp = Path(tempfile.mkdtemp())
        write_repo(temp / "repo")
        reader = SourceReader({"shop": temp / "repo"}, context_dir=temp / "ai-context")
        try:
            actual = render(reader)
        finally:
            reader.store.close()
            shutil.rmtree(temp)
        if os.environ.get("UPDATE_BASELINE"):
            GOLDEN.parent.mkdir(exist_ok=True)
            GOLDEN.write_text(actual, encoding="utf-8", newline="\n")
        self.assertEqual(actual, GOLDEN.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
