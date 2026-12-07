from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_index import write_repo


class CallersTest(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_read_source.server import SourceReader

        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.root = self.temp / "repo"
        write_repo(self.root)
        self.reader = SourceReader({"shop": self.root}, context_dir=self.temp / "ai-context")
        self.addCleanup(self.reader.store.close)

    def test_callers_climb_through_di_grpc_and_back_to_the_http_entry(self) -> None:
        tree = self.reader.callers("shop", "SqlItemRepository.Load")
        self.assertIn("affected entries: CoreProto.GetItem; GET /api/Acb/{id}", tree)
        for expected in (
            "SqlItemRepository.Load  src/Core/CoreProtoService.cs:11-11",
            "SqlItemRepository.FindAsync",
            "L7 CoreProtoService.GetItem  src/Core/CoreProtoService.cs:5-8  [impl IItemRepository]  ← CoreProto.GetItem",
            "CoreProto.GetItem (proto)  protos/core.proto:5-5  [gRPC server]",
            "AcbService.GetAsync  src/Services/AcbService.cs:6-10  [gRPC client]",
            "L15 AcbController.Get  src/Api/AcbController.cs:12-18  [DI IAcbService]  ← GET /api/Acb/{id}",
        ):
            self.assertIn(expected, tree)

    def test_mediatr_handlers_are_reached_from_the_send_call(self) -> None:
        tree = self.reader.callers("shop", "RefreshAcbHandler.Handle")
        self.assertIn("L16 AcbController.Get  src/Api/AcbController.cs:12-18  [MediatR RefreshAcbCommand]  ← GET /api/Acb/{id}", tree)
        self.assertIn("affected entries: GET /api/Acb/{id}; RefreshAcbCommand -> RefreshAcbHandler.Handle", tree)

    def test_recursion_depth_and_an_entry_with_no_callers(self) -> None:
        self.assertIn("⟲ recursive", self.reader.callers("shop", "src/Services/AcbService.cs:12"))
        shallow = self.reader.callers("shop", "SqlItemRepository.Load", max_depth=1)
        self.assertIn("depth limit", shallow)
        self.assertNotIn("AcbController", shallow)
        nobody = self.reader.callers("shop", "GET /api/Acb/{id}")
        self.assertIn("affected entries: GET /api/Acb/{id}", nobody)
        self.assertEqual(nobody.splitlines()[-1].strip(), "AcbController.Get  src/Api/AcbController.cs:12-18  ← GET /api/Acb/{id}")

    def test_read_symbol_returns_code_callers_and_callees_in_one_call(self) -> None:
        result = self.reader.read_symbol("shop", "AcbService.GetAsync", relations=True)
        self.assertIn("var reply", result["content"])
        self.assertEqual([(c["symbol"], c["via"], c["lines"]) for c in result["callers"]],
                         [("AcbController.Get", "DI IAcbService", "L15")])
        self.assertIn(("CoreProto.GetItem (proto)", "gRPC client"), [(c["symbol"], c["via"]) for c in result["callees"]])
        self.assertNotIn("callers", self.reader.read_symbol("shop", "AcbService.GetAsync"))

    def test_outputs_never_contain_the_repository_location(self) -> None:
        outputs = [self.reader.callers("shop", "SqlItemRepository.Load"),
                   self.reader.read_symbol("shop", "AcbService.GetAsync", relations=True)]
        for output in outputs:
            text = output if isinstance(output, str) else json.dumps(output)
            for form in (str(self.root), self.root.as_posix(), str(self.temp)):
                self.assertNotIn(form, text)

    def test_locate_names_the_entries_an_error_affects(self) -> None:
        result = self.reader.locate("shop", "at Shop.Core.SqlItemRepository.Load(Int32 id) in /app/src/Core/CoreProtoService.cs:line 12")
        self.assertEqual(result["affected_entries"], ["CoreProto.GetItem", "GET /api/Acb/{id}"])
        self.assertNotIn(str(self.temp), json.dumps(result))

    def test_bad_input(self) -> None:
        from mcp_read_source.server import SourceReadError

        for call, message in (
            (lambda: self.reader.callers("shop", "AcbService"), "not a type"),
            (lambda: self.reader.callers("shop", "AcbService.GetAsync", max_depth=0), "max_depth"),
            (lambda: self.reader.read_symbol("shop", "AcbService", relations=True), "need a method"),
            (lambda: self.reader.read_symbol("shop", "AcbService.GetAsync", relations="yes"), "boolean"),
        ):
            with self.subTest(message=message), self.assertRaises(SourceReadError) as caught:
                call()
            self.assertIn(message, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
