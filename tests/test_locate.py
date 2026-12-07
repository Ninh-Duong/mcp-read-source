from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_index import write_repo

ORDERS = """namespace Shop.Orders;
public class Handler
{
    public void Run()
    {
        throw new System.Exception("orders");
    }
}
"""
BILLING = ORDERS.replace("Shop.Orders", "Shop.Billing").replace("orders", "billing")
LONG = "namespace Shop.Big;\npublic class Big\n{\n    public void Huge()\n    {\n" + \
    "".join(f"        var v{i} = {i};\n" for i in range(300)) + "    }\n}\n"


class FramesTest(unittest.TestCase):
    def parse(self, text: str):
        from mcp_read_source.languages.csharp.stacktrace import parse_frames

        return [(frame.symbol, frame.path, frame.line) for frame in parse_frames(text)]

    def test_dotnet_stack_trace_keeps_build_paths_and_normalizes_compiler_names(self) -> None:
        trace = """System.InvalidOperationException: boom
   at Shop.Api.AcbController.<Get>d__5.MoveNext() in /app/src/Api/AcbController.cs:line 15
   at Shop.Api.AcbController.<>c__DisplayClass1_0.<Get>b__0(Int32 id) in C:\\agent\\_work\\1\\s\\src\\Api\\AcbController.cs:line 16
   at Shop.Services.AcbService.Map[[System.Int32]](ItemReply reply)
   at System.Threading.Tasks.Task.Run()"""
        self.assertEqual(self.parse(trace), [
            ("Shop.Api.AcbController.Get", "/app/src/Api/AcbController.cs", 15),
            ("Shop.Api.AcbController.Get", "C:\\agent\\_work\\1\\s\\src\\Api\\AcbController.cs", 16),
            ("Shop.Services.AcbService.Map", None, None),
            ("System.Threading.Tasks.Task.Run", None, None),
        ])

    def test_other_input_forms(self) -> None:
        self.assertEqual(self.parse('{"code.filepath": "/src/ASDS.cs", "code.lineno": 100}'), [(None, "/src/ASDS.cs", 100)])
        self.assertEqual(self.parse("code.filepath=/src/ASDS.cs code.lineno=100"), [(None, "/src/ASDS.cs", 100)])
        self.assertEqual(self.parse("ASDS.cs:100"), [(None, "ASDS.cs", 100)])
        self.assertEqual(self.parse("error at ASDS.cs line 100"), [(None, "ASDS.cs", 100)])
        self.assertEqual(self.parse("Shop.Api.AcbController.Get"), [("Shop.Api.AcbController.Get", None, None)])
        self.assertEqual(self.parse("nothing useful here"), [])


class LocateTest(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_read_source.server import SourceReader

        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.root = self.temp / "repo"
        write_repo(self.root)
        for relative, content in {"src/Orders/Handler.cs": ORDERS, "src/Billing/Handler.cs": BILLING,
                                  "src/Big/Big.cs": LONG}.items():
            (self.root / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.root / relative).write_text(content, encoding="utf-8")
        self.reader = SourceReader({"shop": self.root}, context_dir=self.temp / "ai-context")
        self.addCleanup(self.reader.store.close)

    def test_a_build_path_stack_trace_lands_on_the_method_with_the_error_line_marked(self) -> None:
        trace = """System.Exception: boom
   at Shop.Api.AcbController.<Get>d__5.MoveNext() in /app/src/Api/AcbController.cs:line 15
   at Shop.Services.AcbService.GetAsync(Int32 id) in /app/src/Services/AcbService.cs:line 8
   at System.Runtime.CompilerServices.TaskAwaiter.Throw()"""
        result = self.reader.locate("shop", trace)
        self.assertEqual(result["origin"], "src/Api/AcbController.cs:15 in AcbController.Get")
        first = result["frames"][0]
        self.assertEqual((first["start_line"], first["end_line"], first["stale"]), (12, 18, False))
        self.assertIn(">> 15 |         var dto = await _acbService.GetAsync(id);", first["content"])
        self.assertIn("   14 | ", first["content"].replace("\n", " \n").replace("  14 |", "   14 |"))
        self.assertEqual(result["frames"][1]["symbol"], "AcbService.GetAsync")
        self.assertEqual((result["skipped_frames"], result["omitted_frames"]), (1, 0))
        self.assertNotIn(str(self.temp), json.dumps(result))

    def test_symbol_only_and_file_only_inputs(self) -> None:
        by_symbol = self.reader.locate("shop", "Shop.Services.AcbService.GetAsync")["frames"][0]
        self.assertEqual((by_symbol["path"], by_symbol["start_line"]), ("src/Services/AcbService.cs", 6))
        self.assertNotIn("line", by_symbol)
        self.assertNotIn(">>", by_symbol["content"])
        by_file = self.reader.locate("shop", "AcbController.cs line 15")["frames"][0]
        self.assertEqual((by_file["symbol"], by_file["line"]), ("AcbController.Get", 15))
        otel = self.reader.locate("shop", '{"code.filepath":"/build/AcbController.cs","code.lineno":15}')
        self.assertEqual(otel["frames"][0]["symbol"], "AcbController.Get")

    def test_the_longest_path_suffix_then_the_declared_type_pick_the_file(self) -> None:
        billing = self.reader.locate("shop", "at X.Run() in /app/src/Billing/Handler.cs:line 6")["frames"][0]
        self.assertEqual(billing["path"], "src/Billing/Handler.cs")
        orders = self.reader.locate("shop", "at Shop.Orders.Handler.Run() in /app/Handler.cs:line 6")["frames"][0]
        self.assertEqual(orders["path"], "src/Orders/Handler.cs")
        by_namespace = self.reader.locate("shop", "Shop.Billing.Handler.Run")["frames"][0]
        self.assertEqual(by_namespace["path"], "src/Billing/Handler.cs")

    def test_long_methods_are_cut_around_the_error_line_and_frames_are_limited(self) -> None:
        frame = self.reader.locate("shop", "Big.cs:200")["frames"][0]
        numbers = [int(row.split("|")[0].strip(" >")) for row in frame["content"].split("\n")]
        self.assertEqual(len(numbers), 200)
        self.assertIn(200, numbers)
        self.assertTrue(frame["content"].split("\n")[numbers.index(200)].startswith(">>"))
        text = "\n".join(f"at Shop.Api.AcbController.Get() in /a/AcbController.cs:line {n}" for n in (13, 15, 17))
        self.assertEqual(len(self.reader.locate("shop", text, max_frames=2)["frames"]), 2)
        self.assertEqual(self.reader.locate("shop", text, max_frames=2)["omitted_frames"], 1)

    def test_bad_input_fails_with_safe_messages(self) -> None:
        from mcp_read_source.server import SourceReadError

        for kwargs, message in (({"text": "nothing useful here"}, "No application frame"),
                                ({"text": "System.Console.WriteLine"}, "No application frame"),
                                ({"text": ""}, "text must be"),
                                ({"text": "x" * 20_001}, "text must be"),
                                ({"text": "AcbController.cs:15", "max_frames": 0}, "max_frames must be"),
                                ({"text": "Missing.cs:3"}, "No application frame")):
            with self.subTest(kwargs=kwargs), self.assertRaises(SourceReadError) as caught:
                self.reader.locate("shop", **kwargs)
            self.assertIn(message, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
