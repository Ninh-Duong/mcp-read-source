"""HTTP calls and messages between services of one repository, linked by URL and by message type."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from test_impact import PROJECT, write_files

FILES = {
    "src/Web/Web.csproj": PROJECT.format(".Web", '<PackageReference Include="MassTransit.RabbitMQ" />'),
    "src/Orders/Orders.csproj": PROJECT.format(".Web", ""),
    "src/Legacy/Legacy.csproj": PROJECT.format(".Web", '<PackageReference Include="Confluent.Kafka" />'),
    "src/Mail/Mail.csproj": PROJECT.format(".Worker", ""),
    "src/Web/WebController.cs": """namespace Web;
[Route("web")]
public class WebController
{
    private const string ListUrl = "/api/orders";
    private readonly HttpClient _http; private readonly IPublishEndpoint _bus; private readonly IConfiguration _config;
    private readonly ICache _cache;
    [HttpGet("one")] public async Task<int> One(int id) { await _http.GetAsync($"http://orders/api/orders/{id}?full=true"); return 1; }
    [HttpGet("local")] public async Task<int> Local(int id) { var url = $"{_base}/orders/" + id; await _http.GetFromJsonAsync<Order>(url); return 1; }
    [HttpGet("list")] public async Task<int> List() { await _http.GetStringAsync(ListUrl); return 1; }
    [HttpPost("send")] public async Task<int> Post(Order o) { var m = new HttpRequestMessage(HttpMethod.Post, "api/orders"); await _http.SendAsync(m); return 1; }
    [HttpGet("shared")] public async Task<int> Shared() { await _http.GetAsync("api/shared/ping"); return 1; }
    [HttpGet("config")] public async Task<int> Config() { await _http.GetAsync(_config["Url"]); return 1; }
    [HttpGet("elsewhere")] public async Task<int> Elsewhere() { await _http.DeleteAsync("api/nowhere/1"); return 1; }
    [HttpGet("cache")] public async Task<int> Cached() { await _cache.GetAsync("orders"); return 1; }
    [HttpPost("typed")] public async Task<int> Typed() { await _bus.Publish(new OrderCreated()); return 1; }
    [HttpPost("anonymous")] public async Task<int> Anonymous() { await _bus.Publish<OrderShipped>(new { Id = 1 }); return 1; }
    [HttpPost("own")] public async Task<int> Own() { var e = new PriceChanged(); await _events.Dispatch(e); return 1; }
    [HttpPost("lost")] public async Task<int> Lost() { await _bus.Publish(new NobodyListens()); return 1; }
}
""",
    "src/Orders/OrdersController.cs": """namespace Orders;
[Route("api/orders")]
public class OrdersController
{
    private readonly OrderStore _store;
    [HttpGet] public object List() { return _store.All(); }
    [HttpGet("{id:int}")] public object Get(int id) { return _store.Load(id); }
    [HttpPost] public object Create(Order o) { return _store.Save(o); }
}
[Route("api/shared")]
public class SharedController { [HttpGet("ping")] public int Ping() => 1; }
public class OrderStore { public object All() => null; public object Load(int id) => null; public object Save(Order o) => null; }
""",
    "src/Legacy/SharedController.cs": """namespace Legacy;
[Route("api/shared")]
public class SharedController { [HttpGet("ping")] public int Ping() => 2; }
""",
    "src/Mail/Consumers.cs": """namespace Mail;
public class OrderCreatedConsumer : IConsumer<OrderCreated>
{
    private readonly Mailer _mailer;
    public Task Consume(ConsumeContext<OrderCreated> context) { _mailer.Send(1); return null; }
}
public class OrderShippedHandler : IHandleMessages<OrderShipped>
{
    private readonly Mailer _mailer;
    public Task Handle(OrderShipped message, IMessageHandlerContext context) { _mailer.Send(2); return null; }
}
public class PriceReaction : IReactTo<PriceChanged>
{
    private readonly Mailer _mailer;
    public Task When(PriceChanged e) { _mailer.Send(3); return null; }
}
public class ImportedConsumer : IConsumer<FromElsewhere>
{
    private readonly Mailer _mailer;
    public Task Consume(ConsumeContext<FromElsewhere> context) { _mailer.Send(4); return null; }
}
public class OrderCreatedValidator : IValidator<OrderCreated> { public ValidationResult Validate(OrderCreated o) { return null; } }
public class OrderCreatedStore : IRepository<OrderCreated> { public Task Add(OrderCreated o) => null; public Task Remove(OrderCreated o) => null; }
public class OrderConfiguration : IEntityTypeConfiguration<Order> { public void Configure(EntityTypeBuilder<Order> b) { } }
public class Mailer { public void Send(int a) { } }
public class Pager { public void SendPage(int a) { } }
public class Night { private readonly Pager _pager; public void Call() { _pager.SendPage(1, 2); } }
""",
}


class RemoteEdgesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from mcp_read_source.server import SourceReader

        cls.temp = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.temp)
        write_files(cls.temp / "repo", FILES)
        cls.reader = SourceReader({"shop": cls.temp / "repo"}, context_dir=cls.temp / "ai-context")
        cls.addClassCleanup(cls.reader.store.close)

    def entries(self, symbol: str) -> list[str]:
        text = self.reader.callers("shop", symbol)
        return next(row for row in text.splitlines() if row.startswith("affected entries: "))[18:].split("; ")

    def test_http_calls_reach_the_route_of_the_other_service(self) -> None:
        self.assertEqual(self.entries("OrderStore.Load"), ["GET /api/orders/{id:int}", "GET /web/local", "GET /web/one"])
        self.assertEqual(self.entries("OrderStore.All"), ["GET /api/orders", "GET /web/list"])
        self.assertEqual(self.entries("OrderStore.Save"), ["POST /api/orders", "POST /web/send"])

    def test_the_flow_names_the_remote_step(self) -> None:
        text = self.reader.trace("shop", "GET /web/one")
        self.assertIn("1. Web  WebController.One\n2. Orders  OrdersController.Get  "
                      "[HTTP GET api/orders/{}, called at WebController.One L8]\n", text)
        self.assertNotIn("not followed", text)

    def test_the_same_route_in_two_services_is_ambiguous(self) -> None:
        text = self.reader.trace("shop", "GET /web/shared")
        self.assertIn("src/Orders/OrdersController.cs", text)
        self.assertIn("src/Legacy/SharedController.cs", text)
        self.assertEqual(text.count("? ambiguous\n") + text.endswith("? ambiguous"), 2 - text.count("? ambiguous  {"))

    def test_calls_that_cannot_be_linked_are_listed(self) -> None:
        self.assertIn("not followed: HTTP GET (URL built at run time) at WebController.Config L13", self.reader.trace("shop", "GET /web/config"))
        self.assertIn("not followed: HTTP DELETE api/nowhere/1 at WebController.Elsewhere L14", self.reader.trace("shop", "GET /web/elsewhere"))
        self.assertIn("not followed: message NobodyListens at WebController.Lost L19", self.reader.trace("shop", "POST /web/lost"))
        self.assertNotIn("not followed", self.reader.trace("shop", "GET /web/cache"))
        callers = self.reader.callers("shop", "OrderStore.Load")
        self.assertIn("unknown URLs: 1 HTTP call: src/Web/WebController.cs:13", callers)
        self.assertIn("INCOMPLETE", callers)

    def test_messages_reach_their_consumers_whatever_the_library(self) -> None:
        self.assertEqual(self.entries("Mailer.Send"), [
            "POST /web/anonymous", "POST /web/own", "POST /web/typed", "message FromElsewhere -> ImportedConsumer.Consume",
            "message OrderCreated -> OrderCreatedConsumer.Consume", "message OrderShipped -> OrderShippedHandler.Handle",
            "message PriceChanged -> PriceReaction.When"])
        self.assertIn("2. Mail  OrderCreatedConsumer.Consume  [message OrderCreated, called at WebController.Typed L16]",
                      self.reader.trace("shop", "POST /web/typed"))

    def test_a_sending_name_still_respects_the_argument_count(self) -> None:
        self.assertIn("shared by: 0 direct callers", self.reader.callers("shop", "Pager.SendPage"))

    def test_other_generic_interfaces_are_not_consumers(self) -> None:
        names = [m["name"] for m in self.reader.find_entry("shop", "Order", kind="message", limit=50)["matches"]]
        self.assertEqual(sorted(names), ["message OrderCreated -> OrderCreatedConsumer.Consume",
                                         "message OrderShipped -> OrderShippedHandler.Handle"])
        self.assertNotIn("Validator", self.reader.trace("shop", "POST /web/typed"))

    def test_the_map_counts_messages_and_names_the_messaging_packages(self) -> None:
        text = self.reader.map("shop")
        self.assertIn("message 4", text)
        self.assertIn("messaging: MassTransit.RabbitMQ (Web)", text)
        self.assertIn("linked by topic name, not followed: Confluent.Kafka (Legacy)", text)


if __name__ == "__main__":
    unittest.main()
