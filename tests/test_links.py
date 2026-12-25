"""Flows and impact across repositories that the config links."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from test_impact import PROJECT, write_files

STOCK_PROTO = 'syntax = "proto3";\nservice Stock {\n  rpc Take (TakeRequest) returns (TakeReply);\n}\n'
WEB = {
    "src/Web.csproj": PROJECT.format(".Web", ""),
    "protos/stock.proto": STOCK_PROTO,
    "src/ShopController.cs": """namespace Web;
[Route("shop")]
public class ShopController
{
    private readonly HttpClient _http; private readonly IPublishEndpoint _bus;
    private readonly Stock.StockClient _stock; private readonly Price.PriceClient _price; private readonly Rate.RateClient _rate;
    [HttpGet("http")] public async Task<int> Http(int id) { await _http.GetAsync($"api/orders/{id}"); return 1; }
    [HttpGet("grpc")] public async Task<int> Grpc() { await _stock.TakeAsync(new TakeRequest()); return 1; }
    [HttpGet("package")] public async Task<int> Package() { await _price.AskAsync(new AskRequest()); return 1; }
    [HttpPost("bus")] public async Task<int> Bus() { await _bus.Publish(new OrderPlaced()); return 1; }
    [HttpGet("~/api/orders/{id}")] public async Task<int> Proxy(int id) { await _http.GetAsync($"api/orders/{id}"); return 1; }
    [HttpGet("rate")] public async Task<int> Rates() { await _rate.NowAsync(new RateRequest()); return 1; }
    [HttpGet("nowhere")] public async Task<int> Nowhere() { await _http.GetAsync("api/nowhere/1"); return 1; }
}
public class LocalConsumer : IConsumer<OrderPlaced> { public Task Consume(ConsumeContext<OrderPlaced> c) => null; }
""",
}
ORDERS = {
    "src/Orders.csproj": PROJECT.format(".Web", ""),
    "protos/stock.proto": STOCK_PROTO,
    "protos/price.proto": 'syntax = "proto3";\nservice Price {\n  rpc Ask (AskRequest) returns (AskReply);\n}\n',
    "src/Orders.cs": """namespace Orders;
[Route("api/orders")]
public class OrdersController { private readonly Store _store; [HttpGet("{id}")] public int Get(int id) { return _store.Load(id); } }
public class StockService : Stock.StockBase { private readonly Store _store; public override Task<TakeReply> Take(TakeRequest r, ServerCallContext c) { _store.Take(1); return null; } }
public class PriceService : Price.PriceBase { private readonly Store _store; public override Task<AskReply> Ask(AskRequest r, ServerCallContext c) { _store.Ask(1); return null; } }
public class RateService : Rate.RateBase { private readonly Store _store; public override Task<RateReply> Now(RateRequest r, ServerCallContext c) { _store.Rate(1); return null; } }
public class PlacedConsumer : IConsumer<OrderPlaced> { private readonly Store _store; public Task Consume(ConsumeContext<OrderPlaced> c) { _store.Place(1); return null; } }
public class Store { public int Load(int a) => a; public int Take(int a) => a; public int Ask(int a) => a; public int Place(int a) => a; public int Rate(int a) => a; }
""",
}


class LinksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from mcp_read_source.server import SourceReader

        cls.temp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.temp)
        write_files(cls.temp / "web", WEB)
        write_files(cls.temp / "orders", ORDERS)
        cls.reader = SourceReader({
            "web": {"path": cls.temp / "web", "links": ["orders"]},
            "orders": {"path": cls.temp / "orders"},
            "broken": {"path": cls.temp / "web", "links": ["ghost"]},
        }, context_dir=cls.temp / "ai-context")
        cls.addClassCleanup(cls.reader.store.close)

    def test_the_trace_continues_in_the_linked_repository(self) -> None:
        for route, method, how in (
            ("GET /shop/http", "OrdersController.Get", "HTTP GET api/orders/{}"), ("GET /shop/grpc", "StockService.Take", "gRPC Stock.Take"),
            ("GET /shop/package", "PriceService.Ask", "gRPC Price.Ask"), ("POST /shop/bus", "PlacedConsumer.Consume", "message OrderPlaced"),
        ):
            with self.subTest(route=route):
                text = self.reader.trace("web", route)
                self.assertRegex(text, rf"{method}  orders:src/Orders\.cs:\d+-\d+  \[.*\]  {{orders:Orders}}")
                self.assertIn(f"\n2. orders:Orders  {method}  [{how}, called at ShopController.", text)
                self.assertRegex(text, r"Store\.\w+  orders:src/Orders\.cs:8-8")
                self.assertIn("linked: orders (nogit", text)
                self.assertNotIn("not followed", text)

    def test_the_impact_climbs_into_the_repositories_that_use_it(self) -> None:
        for symbol, entries in {
            "Store.Load": "GET /api/orders/{id}; web:GET /api/orders/{id}; web:GET /shop/http", "Store.Take": "Stock.Take; web:GET /shop/grpc",
            "Store.Ask": "Price.Ask; web:GET /shop/package",
            "Store.Place": "message OrderPlaced -> PlacedConsumer.Consume; web:POST /shop/bus",
        }.items():
            with self.subTest(symbol=symbol):
                text = self.reader.callers("orders", symbol)
                self.assertIn(f"affected entries: {entries}\n", text)
                self.assertIn("web:Web: web:", text)
                self.assertRegex(text, r"ShopController\.\w+  web:src/ShopController\.cs:\d+-\d+")
                self.assertIn(f"affects {len(entries.split('; '))} entry points in 2 services", text)

    def test_a_proto_that_comes_from_a_package_on_both_sides(self) -> None:
        self.assertIn("affected entries: web:GET /shop/rate\n", self.reader.callers("orders", "Store.Rate"))
        self.assertIn("RateService.Now  orders:", self.reader.trace("web", "GET /shop/rate"))

    def test_a_route_that_proxies_the_same_path_does_not_call_itself(self) -> None:
        text = self.reader.trace("web", "ShopController.Proxy")
        self.assertIn("OrdersController.Get  orders:", text)
        self.assertEqual(text.count("⟲ recursive"), 1)  # the legend

    def test_a_message_reaches_the_consumers_here_and_there(self) -> None:
        text = self.reader.trace("web", "POST /shop/bus")
        self.assertIn("LocalConsumer.Consume  src/", text)
        self.assertIn("PlacedConsumer.Consume  orders:", text)
        self.assertNotIn("ambiguous\n", text)

    def test_a_flow_that_stays_inside_does_not_open_the_linked_repository(self) -> None:
        self.assertNotIn("linked:", self.reader.trace("orders", "GET /api/orders/{id}"))

    def test_what_no_linked_repository_receives_is_reported(self) -> None:
        self.assertIn("not followed: HTTP GET api/nowhere/1", self.reader.trace("web", "GET /shop/nowhere"))

    def test_an_unreadable_link_makes_the_result_incomplete(self) -> None:
        text = self.reader.trace("broken", "GET /shop/http")
        self.assertIn("linked: ghost (not readable)", text)
        self.assertIn("not followed: HTTP GET api/orders/{}", text)

    def test_linked_files_are_not_evidence_and_no_location_leaks(self) -> None:
        from mcp_read_source import baton

        text = self.reader.trace("web", "GET /shop/http")
        self.assertEqual([item["ref"] for item in baton.evidence("web", text)], ["web:src/ShopController.cs:7-7"])
        for form in (str(self.temp), self.temp.as_posix()):
            self.assertNotIn(form, text)

    def test_the_environment_of_a_linked_repository(self) -> None:
        from mcp_read_source.server import SourceReader

        both, one = {"prod": "p", "dev": "d"}, {"prod": "x"}
        reader = SourceReader({"a": {"path": self.temp, "environments": both, "default_env": "dev", "links": ["b", "c"]},
                               "b": {"path": self.temp, "environments": both, "default_env": "prod"},
                               "c": {"path": self.temp, "environments": one, "default_env": "prod"}},
                              context_dir=self.temp / "unused")
        self.assertEqual(reader._linked_env("a", "b", "prod", None), "prod")
        self.assertEqual(reader._linked_env("a", "b", None, None), "dev")          # the default of the asked project
        self.assertEqual(reader._linked_env("a", "c", "dev", None), None)          # not declared there: its own default
        self.assertEqual(reader._linked_env("a", "b", None, "feature/x"), None)    # a branch is only for the asked project

    def test_links_are_validated_and_shown(self) -> None:
        from mcp_read_source.server import SourceReader, SourceReadError, _project_entry

        self.assertEqual(self.reader.check_connection()["links"], {"broken": ["ghost"], "web": ["orders"]})
        self.assertEqual(_project_entry({"path": "x", "links": ["orders"]}, version=2)["links"], ["orders"])
        for links in ("orders", [1], ["../x"], {"a": 1}):
            with self.subTest(links=links):
                with self.assertRaises(SourceReadError):
                    _project_entry({"path": "x", "links": links}, version=2)
                with self.assertRaises(SourceReadError):
                    SourceReader({"a": {"path": self.temp, "links": links}}, context_dir=self.temp / "unused")


if __name__ == "__main__":
    unittest.main()
