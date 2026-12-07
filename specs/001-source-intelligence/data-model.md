# Data Model

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

## Tầng 1: facts mỗi file (output của pack, chỉ trong RAM)
```json
{ "lang": "cs", "line_count": 120, "usings": ["MediatR"],
  "types": [{ "name": "OrdersController", "namespace": "Wec.Orders.Api.Controllers", "kind": "class",
    "start": 12, "end": 118, "route": "api/[controller]", "bases": [["ControllerBase", ""]],
    "members": [["_orders", "IOrderService", ""]],
    "methods": [{ "name": "Get", "kind": "method", "signature": "public async Task<IActionResult> Get(int id)",
      "start": 40, "end": 58, "params": 1, "required": 1, "http": "GET", "route": "{id}",
      "entry_kind": "http", "entry_detail": null,
      "calls": [[45, "_orders", "", "GetAsync", 1, ""], [52, "_mediator", "", "Send", 1, "GetOrderQuery"]] }] }],
  "registrations": [[30, "scoped", "IOrderService", "OrderService", null]] }
```
Facts của `.csproj`:
`{ "lang": "csproj", "service": { name, kind: web|worker|lib, assembly, root_namespace, target, project_refs[], packages[] } }`

## Tầng 2: SQLite (`SCHEMA_VERSION=2`, `PARSER_VERSION=2`). Ký hiệu ★ là mới.
| Bảng | Cột | Ví dụ |
|---|---|---|
| `meta` | key, value | `branch=origin/release/ss`, `head_commit`, ★`env=dev`, ★`source=git`, ★`languages=csharp,proto`, `generation` |
| `files` | id, path, ★name, ★service_id, ★blob_sha, size, mtime_ns, lang, line_count | `17, …/OrdersController.cs, orderscontroller.cs, 3, 9f3c…` |
| ★`services` | id, file_id, name, dir, kind, assembly, root_namespace, target | `3, 15, Wec.Orders.Api, src/Services/Orders/Wec.Orders.Api, web, …, net8.0` |
| ★`service_refs` | service_id, ref_dir | `3, src/Services/Orders/Wec.Orders.Application` |
| ★`service_packages` | service_id, package | `3, MediatR` |
| `usings`, `types`, `type_bases`, `members`, `registrations` | như schema v1 | |
| ★`entries` | method_id, kind, detail (written by the pack; replaces the planned `methods.entry_kind/detail` columns so one method can carry several entries, e.g. a handler of two requests) | `412, http, NULL` · `530, mediatr, GetOrderQuery,OrderDto` |
| `methods` | như v1 | |
| `calls` | như v1, ★index `calls_name(name)` | `412, 45, _orders, "", GetAsync, 1, ""` |

**Quy tắc:**
- Không lưu nội dung code, không lưu edge.
- `entries.kind` là một trong `http`, `mediatr` (`detail` = generic args của handler), `grpc` (`detail` = service; xác
  nhận proto lúc query).
- Cột/bảng của các phase sau (`files.name/blob_sha/service_id`, `services*`, `calls_name`) được thêm cùng phase dùng
  chúng, mỗi lần bump `SCHEMA_VERSION`.
- DB đặt tên theo label: working copy dùng `<alias>-<branch>`; ref remote dùng `<alias>-origin_<branch>`.
- Env mới được seed từ DB đã có của cùng alias.

## Tầng 3: "docs" render cho AI (cache theo generation)
```
source__map:        | service | kind | dir | http | grpc | mediatr | depends on |
source__map(svc):   ### OrdersController … - GET /api/orders/{id} → OrdersController.Get  …:40-58
source__callers:    affected entries: GET /api/orders/{id}
                    OrderRepository.Load …:80-95
                    └─ L72 OrderService.GetAsync …:60-78 [DI IOrderService]
                       └─ L45 OrdersController.Get …:40-58 ← GET /api/orders/{id}
source__locate:     origin: …/OrderRepository.cs:88 in OrderRepository.Load L80-95 (Wec.Orders.Infrastructure)
                    >> 88 |   return order.Items.Select(Map);
                    affected entries: GET /api/orders/{id}   (+7 framework frames)
```

