# Feature Specification: Source intelligence cho AI Agent

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

**Feature:** Source intelligence cho AI Agent: đọc đúng code theo môi trường, tra lỗi ra đúng method, nắm quan
hệ gọi hàm và bản đồ microservice.
**Actors:**
- AI Agent, gọi qua mcp-hub;
- Developer, người cấu hình project;
- Contributor open source, người viết thêm language pack.

## User Scenarios & Testing

### US1 – Đọc code mới nhất theo môi trường (P1)
Developer khai báo repo `wec-be` kèm `url` và ba môi trường: PROD `release/eagers`, STG `release/staging`, DEV
`release/ss`. Khi Agent gọi tool không kèm env hay branch, MCP đọc **commit mới nhất** của `default_env`. Khi Agent
truyền `env` hoặc `branch`, MCP đọc đúng branch đó mà không đụng working copy.
**Independent test:** đẩy một commit mới lên remote DEV, rồi gọi `source__find_entry` không kèm tham số.
Header phải hiện commit mới, và kết quả phải có endpoint vừa thêm.

**Acceptance:**
1. Remote có commit mới, Agent gọi tool → MCP tự fetch, rồi trả kết quả theo commit mới.
2. Agent gọi lại trong vòng 60 giây → không có truy cập mạng nào.
3. `env="prod"` trong lúc working copy đang ở `release/ss` → kết quả lấy từ `release/eagers`.
4. Mất mạng hoặc credential hết hạn → vẫn trả lời bằng commit local gần nhất, header ghi `remote: unreachable`.

### US2 – Từ lỗi OpenObserve tới đúng method (P1)
Agent dán một stack trace .NET, trường OTel (`code.filepath`/`code.lineno`), `ASDS.cs:100` hoặc `Ns.Class.Method`
vào. MCP trả về method chứa dòng lỗi kèm code, dòng lỗi được đánh dấu `>>`. Kèm theo là service và các frame
app khác.
**Independent test:** đưa stack trace mang đường dẫn lúc build `/app/src/.../X.cs:line 11`. Kết quả phải trỏ đúng
`path:line` tương đối trong repo, có method bao quanh và đoạn code.

**Acceptance:**
1. Frame async `<Get>d__5.MoveNext()` → map về `Type.Get`.
2. Basename trùng ở 2 service → chọn file có suffix path khớp dài nhất.
3. Frame không có trong index của branch (framework, thư viện, repo khác) → không in code, chỉ đếm trong `skipped_frames`.
4. Kết hợp với US1: `env="prod"` → đọc code của `release/eagers`.

### US3 – Quan hệ gọi hàm hai chiều (P2)
Agent muốn biết hàm A gọi những hàm nào (đã có `trace`) và **ai gọi A, A thuộc API nào**.
**Independent test:** `source__callers("SqlItemRepository.Load")` trả về cây ngược tới `GET /api/acb/{id}`,
đi qua cả DI lẫn gRPC.

**Acceptance:**
1. Kết quả liệt kê `affected entries`.
2. `read_symbol(relations=true)` trả code kèm callers và callees 1 cấp trong **một** lần gọi.
3. US2 bổ sung thêm `affected entries` cho frame origin.

### US4 – Bản đồ microservice (P2)
Agent cần một bản đồ toàn repo: service (mỗi `.csproj` là một service), controller, endpoint, gRPC, MediatR và
service phụ thuộc.
**Independent test:** dùng fixture có 2 `.csproj`. `source__map` đếm đúng số endpoint của từng service, cột
`depends on` khớp `ProjectReference`.

**Acceptance:**
1. `source__map(service="orders")` chịu được lỗi gõ và liệt kê `VERB /route → Handler path:start-end`.
2. `find_entry` có thêm bộ lọc `service`.

### US5 – Khai báo ngôn ngữ và viết language pack mới (P3)
Developer khai báo `languages` cho từng project, hoặc bỏ trống để dùng mọi pack đã đăng ký (tự detect bị hoãn: chỉ có một pack). Contributor thêm một ngôn ngữ mới bằng
cách tạo một pack, không sửa phần lõi.
**Independent test:** đăng ký một pack giả trong test, có `suffixes=(".foo",)`. File `.foo` phải được index, và
tool có thể outline được file đó.

**Acceptance:**
1. `check_connection` trả về ngôn ngữ của từng alias.
2. Ngôn ngữ lạ → báo lỗi rõ ràng.
3. Đổi danh sách ngôn ngữ → index được reset.

### Edge cases
- Branch khai báo không tồn tại trên remote.
- Remote đổi URL.
- Repo không có `.git` (nogit).
- Detached HEAD.
- Stack trace lớn hơn 20 KB.
- Stack trace không có frame app nào.
- Method dài hơn 200 dòng.
- Cây callers có đệ quy hoặc rất sâu.
- `.csproj` lồng thư mục.
- Hai process MCP cùng fetch một lúc.

## Functional Requirements
- **FR-001:** Config v2 cho mỗi project gồm `path`, `url`, `languages?`, `environments{env: branch}`,
  `default_env`, `fetch{mode, min_interval_seconds, timeout_seconds}`. Config v1 vẫn hợp lệ.
- **FR-002:** Chọn ref theo thứ tự `branch` > `env` > `default_env` > working copy.
- **FR-003:** Freshness của remote theo các lớp TTL → `ls-remote` → fetch một branch. Chỉ fetch khi sha remote
  khác sha local. `fetch.mode` là `auto` hoặc `off`.
- **FR-004:** Index và đọc nội dung của branch không checkout trực tiếp từ git objects, không ghi ra working tree.
- **FR-005:** Khi fetch lỗi thì dùng ref local, tool không fail.
- **FR-006:** Mỗi kết quả có header gồm `env`, `branch`, `commit`, trạng thái `remote`.
- **FR-007:** `source__locate` hỗ trợ đủ 4 dạng input ở US2 và map đường dẫn build theo suffix.
- **FR-008:** `source__callers` và `read_symbol(relations)` có cùng ngữ nghĩa resolve với `trace`.
- **FR-009:** `source__map` gom theo `.csproj`, đếm entry theo loại, liệt kê phụ thuộc.
- **FR-010:** Language pack là plugin: pure, picklable, không I/O, không spawn process.
- **FR-011:** Output, lỗi và log không bao giờ chứa path tuyệt đối, URL, credential hay khoá.
- **FR-012:** (bỏ, T048) Warm-up nền khi khởi động và `fetch.mode=background`. Index đã lưu mã hoá nên khởi động lại chỉ tốn ~0,1 s giải mã; build đầy đủ (3,5 đến 6,7 s) chỉ xảy ra một lần cho mỗi branch; sau fetch chỉ quét incremental (~0,15 s). Warm-up chỉ che được chi phí mạng của lần gọi đầu mỗi process, và đòi thread nền trong khi kết nối SQLite chỉ dùng được ở một thread. Mở lại nếu số đo T045 cho thấy fetch thật vượt SC-002.

## Success Criteria
- **SC-001:** Gọi lặp lại trong TTL: gate ≤ 5 ms.
- **SC-002:** Commit mới trên remote xuất hiện trong kết quả ≤ 5 s ở lần gọi kế tiếp, tính cả fetch và
  index incremental.
- **SC-003:** `locate`, `callers`, `map` mỗi lệnh ≤ 100 ms trên repo tham chiếu (~6.900 file) khi index đã nóng. Ngoại lệ có chặn trên: `callers` ở method hub (hàng trăm đến hàng nghìn lời gọi cùng tên) lần đầu mất ≤ ~200 ms, các lần sau được memo (~1 ms).
- **SC-004:** Từ stack trace tới method kèm code: **1** lần gọi tool, thay vì search rồi read nhiều lần.
- **SC-005:** Refactor language pack giữ nguyên output: `trace` và `find_entry` trên fixture khác 0 dòng.
- **SC-006:** 100% test an toàn đều pass, tức không có path tuyệt đối hay URL trong output.

## Key Entities
- Project
- Environment
- SourceRef (worktree | git ref)
- LanguagePack
- Service
- File
- Type
- Method
- Entry (http | mediatr | grpc)
- Call
- Registration
- Frame (symbol, path, line)

## Assumptions
- Bản build lên production được tạo từ đúng branch đã khai báo cho môi trường đó.
- Máy chạy MCP có sẵn credential git, qua credential helper của user.
- Chỉ hỗ trợ C#/.NET và proto ở bản này.

