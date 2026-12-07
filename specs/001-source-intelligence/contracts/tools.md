# Contract: thay đổi MCP tools

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

| Tool | Tham số mới | Trả về |
|---|---|---|
| Mọi tool có gate | `env?` (`prod\|stg\|dev`, theo config), `branch?` | Header có thêm `env`, `remote` (`up to date`, `fetched`, `unreachable`, `checked Ns ago`) |
| `source__check_connection` | — | `configured_projects`, ★`languages{alias:[…]}`, ★`environments{alias:{env:branch}}` (không có URL) |
| `source__find_entry` | ★`service?` | Mỗi match có thêm ★`service` |
| `source__read_symbol` | ★`relations?: bool` | Thêm ★`callers[]`, `callees[]`: `{symbol, at, via, lines}` (≤ 30 mỗi bên, `relations_truncated`) |
| ★`source__map` | `project`, `service?` | Text Markdown (bản đồ toàn repo hoặc một service) |
| ★`source__callers` | `project`, `symbol`, `max_depth?` | Text: header `affected entries` + cây ngược |
| ★`source__locate` | `project`, `text` (≤ 20 KB), `max_frames?` (≤ 10, mặc định 5) | JSON: `origin`, `frames[]` (`path`, `line`, `symbol`, `start_line`, `end_line`, `service`, `content`, `stale`), `affected_entries[]`, `affected_entries_partial?`, `omitted_frames`, `skipped_frames` (frames not in the branch's index: framework, libraries, other repositories; replaces `framework_frames`) |

Lỗi mới, an toàn để trả cho agent:
- `Unknown environment`
- `Unknown language`
- `Branch not found on remote`
- `No application frame in input`
- `Several services match` / `No service matches` (`source__map`, `find_entry(service)`)

`Unknown language` được báo lúc nạp config, không phải lỗi của một tool call.

