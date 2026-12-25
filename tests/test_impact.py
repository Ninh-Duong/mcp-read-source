"""What a change to a method, property, constructor or type affects: no silent "nothing is affected"."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

PROJECT = '<Project Sdk="Microsoft.NET.Sdk{}"><ItemGroup>{}</ItemGroup></Project>\n'
FILES = {
    "src/Web/Web.csproj": PROJECT.format(".Web", ""),
    "src/Lib/Lib.csproj": PROJECT.format("", ""),
    "src/Jobs/Jobs.csproj": PROJECT.format(".Worker", ""),
    "protos/stock.proto": 'syntax = "proto3";\nservice Stock {\n  rpc Take (TakeRequest) returns (TakeReply);\n}\n',
    "src/Jobs/StockService.cs": """namespace Jobs;
public class StockService : Stock.StockBase
{
    private readonly Svc _svc;
    public override Task<TakeReply> Take(TakeRequest r, ServerCallContext c) { _svc.Reserve(1); return null; }
}
""",
    "src/Web/XController.cs": """namespace Web;
[Route("api/x")]
public class XController
{
    private readonly BaseSvc _svc; private readonly Helper _helper; private readonly IPriced _priced;
    private readonly JobBase _job; private readonly Stock.StockClient _stock; private readonly IRemote _remote;
    [HttpGet("virtual")] public int V() { return _svc.Calc(1); }
    [HttpGet("prop")] public int P() { return _helper.Total; }
    [HttpGet("ctor")] public int C() { var w = new Widget(1); return 1; }
    [HttpGet("target-new")] public int N() { Gadget w = new(1); return 1; }
    [HttpGet("group")] public object G() { return items.Select(Helper.MapItem); }
    [HttpGet("factory")] public int F() { var s = Factory.Create(); return s.Shared(1); }
    [HttpGet("priced")] public int I() { return _priced.Price(1); }
    [HttpGet("job")] public int J() { return _job.Run(); }
    [HttpGet("stock")] public async Task<int> S() { await _stock.TakeAsync(new TakeRequest()); return 1; }
    [HttpGet("remote")] public int R() { return _remote.Ping(); }
    [HttpGet("name")] public string Na() { return nameof(Helper.Unused); }
}
""",
    "src/Lib/Lib.cs": """namespace Lib;
public class BaseSvc { public virtual int Calc(int a) => a; }
public class DerivedSvc : BaseSvc { public override int Calc(int a) => a + 1; }
public class Helper
{
    public int Total { get { return Deep.Sum(1); } }
    public int Twice => Total;
    public static int MapItem(int x) => x;
    public static int Unused(int x) => x;
}
public class Deep { public static int Sum(int x) => x; public static void Init(int x) { } }
public class Widget { public Widget(int a) { Deep.Init(a); } }
public class Gadget { public Gadget(int a) { Deep.Init(a); } }
public class Svc { public int Shared(int a) => a; public int Reserve(int a) => a; }
public static class Factory { public static Svc Create() => new Svc(); }
public interface IPriced { int Price(int a); }
public class Priced : IPriced { private readonly int _rate; public Priced(int rate) { _rate = rate; } public int Price(int a) => a; }
public abstract class JobBase { public int Run() { return Step(); } protected abstract int Step(); }
public class RealJob : JobBase { protected override int Step() => 1; }
public class LeafJob : RealJob { protected override int Step() => 3; }
public interface IRemote { int Ping(); }
public class Other { public int Lonely(int a) => a; }
public class Dto { public int Id { get; set; } }
""",
    "src/Jobs/Worker.cs": """namespace Jobs;
public class Worker : BackgroundService
{
    private readonly Svc _s;
    protected override Task ExecuteAsync(CancellationToken t) { _s.Shared(1); return null; }
}
""",
    "tests/Lib.Tests/SvcTests.cs": """namespace Lib.Tests;
public class SvcTests { public void Reserves() { Svc s = new Svc(); s.Reserve(1); } }
""",
}


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(content, encoding="utf-8")


class ImpactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from mcp_read_source.server import SourceReader

        cls.temp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.temp)
        write_files(cls.temp / "repo", FILES)
        cls.reader = SourceReader({"shop": cls.temp / "repo"}, context_dir=cls.temp / "ai-context")
        cls.addClassCleanup(cls.reader.store.close)

    def line(self, symbol: str, label: str) -> str:
        text = self.reader.callers("shop", symbol)
        return next((row[len(label) + 2:] for row in text.splitlines() if row.startswith(f"{label}: ")), "")

    def test_every_kind_of_use_reaches_its_entry(self) -> None:
        for symbol, route in {
            "IPriced.Price": "priced", "Priced.Price": "priced", "DerivedSvc.Calc": "virtual", "BaseSvc.Calc": "virtual",
            "JobBase.Step": "job", "RealJob.Step": "job", "LeafJob.Step": "job", "Helper.Total": "prop",
            "Deep.Sum": "prop", "Widget.Widget": "ctor", "Gadget.Gadget": "target-new", "Helper.MapItem": "group",
            "IRemote.Ping": "remote", "Priced.Priced": "priced",
        }.items():
            with self.subTest(symbol=symbol):
                self.assertEqual(self.line(symbol, "affected entries"), f"GET /api/x/{route}")

    def test_the_constructor_reaches_both_new_expressions(self) -> None:
        self.assertEqual(self.line("Deep.Init", "affected entries"), "GET /api/x/ctor; GET /api/x/target-new")

    def test_entries_are_grouped_by_service_and_tests_are_counted_apart(self) -> None:
        self.assertEqual(self.line("Svc.Reserve", "by service"), "Jobs: Stock.Take | Web: GET /api/x/stock")
        self.assertEqual(self.line("Svc.Reserve", "shared by"), "1 direct caller in 1 service")
        self.assertEqual(self.line("Svc.Reserve", "tests"), "1 test method reaches it")
        self.assertIn("affects 2 entry points in 2 services", self.line("Svc.Reserve", "verdict"))
        self.assertNotIn("INCOMPLETE", self.line("Svc.Reserve", "verdict"))

    def test_a_worker_is_a_root_and_an_untyped_receiver_is_reported(self) -> None:
        self.assertEqual(self.line("Svc.Shared", "other roots"), "Worker.ExecuteAsync (BackgroundService)")
        self.assertIn("src/Web/XController.cs:12", self.line("Svc.Shared", "not verified"))
        self.assertIn("INCOMPLETE", self.line("Svc.Shared", "verdict"))

    def test_nothing_found_is_never_stated_as_safe(self) -> None:
        self.assertTrue(self.line("Other.Lonely", "affected entries").startswith("none found"))
        self.assertIn("not proof", self.line("Other.Lonely", "verdict"))
        self.assertTrue(self.line("Helper.Unused", "affected entries").startswith("none found"))  # only nameof()

    def test_a_type_is_the_union_of_its_methods(self) -> None:
        self.assertEqual(self.line("Helper", "affected entries"), "GET /api/x/group; GET /api/x/prop")
        from mcp_read_source.server import SourceReadError
        with self.assertRaises(SourceReadError):
            self.reader.callers("shop", "Dto")

    def test_the_trace_numbers_the_steps_between_services(self) -> None:
        text = self.reader.trace("shop", "GET /api/x/stock")
        self.assertIn("flow:\n1. Web  XController.S\n2. Jobs  StockService.Take  [gRPC Stock.Take, called at XController.S L15]\n"
                      "3. Lib  Svc.Reserve  [called at StockService.Take L5]\n", text)
        self.assertIn("[gRPC server]  {Jobs}", text)

    def test_the_trace_follows_overrides_properties_and_unimplemented_interfaces(self) -> None:
        job = self.reader.trace("shop", "GET /api/x/job")
        self.assertIn("RealJob.Step", job)
        self.assertIn("LeafJob.Step", job)
        self.assertIn("Deep.Sum", self.reader.trace("shop", "GET /api/x/prop"))
        self.assertIn("IRemote.Ping", self.reader.trace("shop", "GET /api/x/remote"))

    def test_locate_reports_the_same_entries(self) -> None:
        found = self.reader.locate("shop", "Lib.DerivedSvc.Calc")
        self.assertEqual(found["affected_entries"], ["GET /api/x/virtual"])


if __name__ == "__main__":
    unittest.main()
