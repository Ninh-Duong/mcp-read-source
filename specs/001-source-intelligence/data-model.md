# Data Model

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07 (aligned with the delivered code 2026-12-08)

The authoritative description of the stored schema is `docs/ai-context.md`; this file explains the three layers.

## Tầng 1: facts mỗi file (output của `LanguagePack.parse`, chỉ trong RAM)
```json
{ "lang": "cs", "line_count": 120, "usings": ["MediatR"],
  "types": [{ "name": "OrdersController", "namespace": "Wec.Orders.Api.Controllers", "kind": "class",
    "start": 12, "end": 118, "route": "api/[controller]", "bases": [["ControllerBase", ""]],
    "members": [["_orders", "IOrderService", ""]],
    "methods": [{ "name": "Get", "kind": "method", "signature": "public async Task<IActionResult> Get(int id)",
      "start": 40, "end": 58, "params": 1, "required": 1, "variadic": 0, "extension": 0, "override": 0,
      "http": "GET", "route": "{id}",
      "entries": [["http", null]],
      "calls": [[45, "_orders", "", "GetAsync", 1, ""], [52, "_mediator", "", "Send", 1, "GetOrderQuery"]] }] }],
  "registrations": [[30, "scoped", "IOrderService", "OrderService", null]] }
```
Facts của một `.csproj` (language pack `csharp`, `xml.etree`, DTD/entity bị từ chối) có thêm khoá `service` và không có `types`:
`(name, dir, kind, root_namespace, target, refs, packages)`, trong đó `kind` là `web|worker|exe|lib`, `refs` là các đường dẫn
`.csproj` tương đối repo và `packages` là tên package (cả hai nối bằng dòng mới).

## Tầng 2: SQLite (`SCHEMA_VERSION=3`, `PARSER_VERSION=2`)
| Bảng | Cột | Ghi chú |
|---|---|---|
| `meta` | key, value | `branch` (`origin/release/ss` cho ref remote), `head_commit`, `languages` (đổi danh sách thì reset), `generation`, … |
| `files` | id, path, size, mtime_ns, `sha1`, lang, line_count | `sha1` là git blob sha (so sánh incremental theo blob khi đọc từ git objects) |
| `services` | file_id (PK), name, dir, kind, root_namespace, target, refs, packages | một dòng cho mỗi `.csproj`; file thuộc service có `dir` là prefix dài nhất (tính lúc query, không lưu) |
| `usings`, `types`, `type_bases`, `members`, `registrations` | như schema v1 | |
| `entries` | method_id, kind, detail | `http`, `mediatr` (`detail` = generic args của handler), `grpc` (`detail` = service; xác nhận proto lúc query). Một method có thể có nhiều entry |
| `methods`, `calls` | như v1 | thêm index `calls_name(name)` (Phase 9, T044): `callers` quét `calls` theo tên cho từng method của cây ngược; không đổi schema version vì `CREATE INDEX IF NOT EXISTS` chạy mỗi lần mở |

**Quy tắc:**
- Không lưu nội dung code, không lưu edge; edge được resolve lúc query (xuôi: `resolve`, ngược: `callers`).
- Cột/bảng mới chỉ được thêm cùng phase dùng chúng, mỗi lần bump `SCHEMA_VERSION`; trước đó không có `files.name`,
  `files.service_id`, `service_refs`, `service_packages`, `methods.entry_kind`: những thứ đó đã được cân nhắc và bỏ (YAGNI).
- DB đặt tên theo label: working copy `<alias>-<branch>`; ref remote `<alias>-origin_<branch>` (ký tự lạ thành `_`).
- Env mới được seed từ DB đã có của cùng alias.

## Tầng 3: "docs" render cho AI (cache theo generation, không ghi file)
```
source__map:        | service | kind | dir | http | grpc | mediatr | depends on |
source__map(svc):   service: Wec.Orders.Api | kind: web | dir: … | target: net8.0 | root namespace: …
                    depends on: … | depended on by: …
                    http (n)
                    - GET /api/orders/{id} → OrdersController.Get  …:40-58
source__callers:    affected entries: GET /api/orders/{id}
                    OrderRepository.Load …:80-95
                    └─ L72 OrderService.GetAsync …:60-78 [DI IOrderService]
                       └─ L45 OrdersController.Get …:40-58 [DI IOrderService]  ← GET /api/orders/{id}
source__locate:     origin: …/OrderRepository.cs:88 in OrderRepository.Load
                    >> 88 |   return order.Items.Select(Map);
                    affected_entries: [GET /api/orders/{id}]   skipped_frames: 7
```
