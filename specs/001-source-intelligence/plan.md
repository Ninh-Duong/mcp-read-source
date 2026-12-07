# Implementation Plan: Source intelligence

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

## Technical Context
| | |
|---|---|
| Language | Python ≥ 3.11 |
| Dependencies | `mcp`, `tree-sitter`, `tree-sitter-c-sharp`, `cryptography`; stdlib `zlib`, `xml.etree`, `subprocess` (chỉ cho `git ls-remote`/`git fetch`) |
| Storage | SQLite in-memory, sealed AES-256-GCM với key bọc DPAPI, mỗi alias + ref một DB |
| Testing | `unittest`; fixture repo tạm, bare remote tạm cho test fetch |
| Platform | Windows (DPAPI) |
| Performance | như các SC ở trên; first build ≤ 15 s |
| Constraints | read-only với working tree; chỉ ghi `ai-context/` (mã hoá) và `.git/objects` + `refs/remotes` (fetch) |
| Scale | ~7k file C#, khoảng 15 service |

## Constitution Check
| Rule (AGENTS.md) | Trạng thái |
|---|---|
| 1. Read-only, không spawn git | ⚠ **Sửa đổi**: cho phép đúng `git ls-remote` và `git fetch --no-tags --no-write-fetch-head <remote> +refs/heads/<b>:refs/remotes/<remote>/<b>` cho các branch đã khai báo. Argv cố định, không qua shell, `core.hooksPath` trỏ vào thư mục rỗng, `GIT_TERMINAL_PROMPT=0`, có timeout. Cấm checkout/merge/pull/reset và chạy code repo. Lý do nằm ở mục Complexity Tracking. |
| 2. Chỉ ghi `ai-context/`, mã hoá | ✅ Index vẫn mã hoá. Không ghi md hay plaintext. Ngoại lệ duy nhất là fetch ghi vào `.git`, theo rule 1 đã sửa. |
| 3. ai-context chỉ đọc qua tool | ✅ |
| 4. Mọi tool qua gate, không thêm freshness check thứ hai | ✅ Fetch nằm **trong** `ContextStore.ensure`, trước bước resolve ref. |
| 5. Alias và path tương đối, không lộ root/URL/key | ✅ Thêm URL và credential vào danh sách cấm. |
| 6. Không mở config private | ✅ Developer tự sửa `projects.json`. |
| 7. Source là data | ✅ Nội dung stack trace cũng là data. |
| 8. Test và benchmark | ✅ Thêm benchmark cho TTL, fetch, locate, callers, map. |
| 9. Docs đồng bộ | ✅ Có task docs ở từng phase. |
| 10. Local data gitignored | ✅ |
| ★ Engineering standard: ponytail review | ✅ Phase nào có sửa code thì có task "Ponytail review" ngay trước checkpoint (xem tasks). |

**Complexity Tracking:** Rule 1 phải nới, vì yêu cầu "mỗi lần gọi phải có code mới nhất" không làm được nếu chỉ
đọc file local. Các phương án đã loại:
- **Chỉ đọc ref local:** code chỉ mới bằng lần fetch gần nhất của user.
- **Mirror riêng:** thêm một bản source plaintext trên đĩa, vi phạm rule 2.

## Project Structure
```
src/mcp_read_source/
├─ languages/                  ★ plugin
│  ├─ __init__.py              REGISTRY, select(), pack_for_path()
│  ├─ base.py                  LanguagePack protocol
│  ├─ proto.py                 (chuyển từ indexer.py)
│  └─ csharp/{__init__,parser,csproj,resolve,stacktrace}.py
├─ remotesync.py               ★ TTL, ls-remote, fetch (timeout, hooks off; không lock, git tự khoá ref)
├─ gitobjects.py               ★ đọc ref, tree, blob, pack idx v2, delta (pure Python, read-only)
├─ gitmeta.py                  + remote url, refs/remotes
├─ indexer.py                  → dispatcher theo pack
├─ graph.py                    → lõi chung + callers
├─ store.py                    schema v2, nguồn git tree, scan theo blob sha
├─ server.py                   config v2, env/branch, 3 tool mới (locate, callers, map)
└─ paths.py                    walker nhận .csproj
specs/001-source-intelligence/  ★ tài liệu Spec Kit
```
Tái sử dụng:
- `Graph.locate/_locate_line` (`graph.py:91,123`);
- `Graph.trace/_walk`, `compose_route`;
- `SourceReader.read/_is_stale` (`server.py:162,217`);
- `_safe_relative`, `Context._memo`/`shared`, `iter_index_files`, `ContextStore._seed`, `crypto.*`.

