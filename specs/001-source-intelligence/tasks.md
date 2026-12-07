# Tasks: Source intelligence

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

**Format:** `- [ ] Txxx [P] [USn] mô tả + file` (`[x]` xong, `[~]` xong một phần, phần còn lại ghi ngay trong dòng). Test được viết trước, ngay trong từng story.

## Phase 1: Setup
- [x] T001 Init Spec Kit và constitution (gồm Amendment A của rule 1) vào `.specify/memory/constitution.md`. `AGENTS.md` rule 1 được sửa cùng lúc với code fetch (T019), để docs không nói điều code chưa làm
- [x] T002 [P] Baseline golden `tests/baseline/fixture.txt` (trace, find_entry, outline, search) + `tests/test_baseline.py` để đối chiếu SC-005
- [x] T003 [P] Mở rộng `scripts/benchmark.py`: mỗi bước (TTL/fetch, locate, callers, map) được thêm cùng task của tool đó, không thêm trước (tránh code chết)

## Phase 2: Foundational (chặn mọi story)
- [x] T004 Tạo `languages/base.py` (LanguagePack protocol) và `languages/__init__.py` (REGISTRY, get, detect)
- [x] T005 Chuyển parser C# sang `languages/csharp/parser.py`, proto sang `languages/proto.py`; `indexer.py` thành dispatcher nhận `languages`
- [x] T006 Chuyển `resolve/_receiver_types/_methods_on/_implementations` sang `languages/csharp/resolve.py`; `graph.py` gọi `pack.resolver`
- [x] T007 Pack ghi bảng `entries(method_id, kind, detail)`; `store.entry_rows()` thành truy vấn chung; `HANDLER_BASES` chuyển vào pack C#
- [x] T008 Schema v2: bảng `entries`, `meta.languages`; bump `SCHEMA_VERSION`/`PARSER_VERSION`. Các cột `files.name/service_id/blob_sha`, `calls_name`, `meta.env/source` thêm cùng phase dùng chúng (tránh cột chết)
- [x] T009 Config v2 (`path`, `languages`; `url/environments/fetch` thêm ở Phase 3) trong `server.load_projects` (tương thích v1) và `config/projects.example.json`
- [x] T010 Chạy test cũ và so với baseline T002 (SC-005); chạy benchmark
- [x] T010a Ponytail review diff Phase 2: gọt protocol và registry ở mức tối thiểu đủ cho 2 pack hiện có, không thêm hook "để dành"; rồi chạy lại test, benchmark, so baseline; ghi `reviews/phase-2.md`

**Checkpoint:** output không đổi, test xanh, ponytail review xong.

## Phase 3: US1 – Code mới nhất theo env/branch (P1) 🎯 MVP
- [x] T011 [P] [US1] Test `gitobjects`: loose object, pack + OFS/REF delta, đi qua tree (`tests/test_gitobjects.py`)
- [x] T012 [P] [US1] Test fetch bằng bare remote tạm: commit mới được thấy, TTL không gọi git, `env=prod`, unreachable thì dùng local, URL không lọt vào output (`tests/test_remote.py`)
- [x] T013 [US1] `gitobjects.py`: resolve ref, đọc commit/tree/blob, pack idx v2, delta
- [x] T014 [US1] `gitmeta.py` public `locate_git_dirs/read_ref`; `remotesync.remote_name` khớp `url` với `remote.*.url`
- [x] T015 [US1] `remotesync.py`: TTL trong RAM, `ls-remote`, fetch một branch (argv cố định, hooks tắt, timeout). Không có file lock: git tự khoá ref, fetch lỗi thì dùng ref local
- [x] T016 [US1] `store.py`: nguồn git-tree, scan incremental theo blob sha, label `origin/<b>`, seed theo env, header `remote`
- [x] T017 [US1] `server.py`: tham số `env/branch` cho mọi tool có gate, thứ tự ưu tiên ref, đọc nội dung blob trong `read/read_symbol/search`
- [~] T018 [US1] `fetch.mode` auto/off đã xong. BỎ (T048): warm-up nền và mode `background` (cần thread nền, mà kết nối SQLite chỉ dùng được trong một thread; không có số đo cho thấy cần)
- [x] T019 [US1] Docs: `ai-context.md` (freshness, label), `tools.md`, `architecture.md`, `development.md` (checklist bảo mật)
- [x] T019a [US1] Ponytail review diff Phase 3: `gitobjects` chỉ đọc đúng những object type cần, không bọc `subprocess` thêm lớp; rồi chạy lại test và benchmark; ghi `reviews/phase-3.md`

**Checkpoint:** US1 dùng độc lập được; benchmark đạt SC-001 và SC-002; ponytail review xong.

## Phase 4: US2 – Từ lỗi tới method (P1)
- [x] T020 [P] [US2] Test parse: stack trace, OTel fields, `File.cs:100`, `File.cs line 100`, `Ns.Class.Method`, async MoveNext, lambda (`tests/test_locate.py`)
- [x] T021 [P] [US2] Test map path: path build tới suffix, basename trùng ở 2 service, frame ngoài index (`skipped_frames`, thay cho danh sách tiền tố framework), input > 20 KB
- [x] T022 [US2] `languages/csharp/stacktrace.py`: parser pure, chuẩn hoá tên frame
- [x] T023 [US2] `store.py`: query `files_named` (LIKE trên `files.path`, không thêm cột `name` và không đổi schema: 2,2 ms trên 7.108 file); `graph.py`: chọn file khớp theo suffix + namespace
- [x] T024 [US2] `server.py`: tool `source__locate` (code với dòng `>>`, `service`, `stale`, `skipped_frames`)
- [x] T025 [US2] Docs `tools.md`; benchmark locate (SC-003)
- [x] T025a [US2] Ponytail review diff Phase 4: ít regex nhất có thể, tái dùng `Graph._locate_line` và `SourceReader.read`; ghi `reviews/phase-4.md`

## Phase 5: US3 – Quan hệ hai chiều (P2)
- [x] T026 [P] [US3] Test callers: DI, gRPC client→server, MediatR Send→Handle, đệ quy, `affected entries` (`tests/test_index.py`)
- [x] T027 [US3] `store.py`: `calls_named(names, arg0?)` và `entries_of` (index `calls_name` thêm ở T044 sau khi đo hub methods); `graph.py`: `callers_of()` có memo theo generation; `Resolver.callers` trong pack C#
- [x] T028 [US3] Tool `source__callers`; cờ `relations` cho `read_symbol`
- [x] T029 [US3] Bổ sung `affected_entries` vào `source__locate`
- [x] T030 [US3] Docs `tools.md`, `architecture.md`; benchmark callers
- [x] T030a [US3] Ponytail review diff Phase 5: `callers` tái dùng `_walk`/`resolve`, không viết walker thứ hai; ghi `reviews/phase-5.md`

## Phase 6: US4 – Bản đồ microservice (P2)
- [x] T031 [P] [US4] Fixture 2 `.csproj` (web + lib) và test `map`/`service filter`
- [x] T032 [US4] `languages/csharp/csproj.py` (XML an toàn: chặn DTD/entity), walker nhận `.csproj`
- [x] T033 [US4] `store.py`: một bảng `services` (refs/packages là text nối dòng, thay cho `service_refs`/`service_packages`); file thuộc service có `dir` là prefix dài nhất, tính lúc query nên không có cột `files.service_id`; SCHEMA_VERSION 3
- [x] T034 [US4] Tool `source__map`; `find_entry(service=…)`; `service` trong locate (callers: không thêm, cây đã có path; hoãn)
- [x] T035 [US4] Docs `tools.md`, `ai-context.md` (schema); benchmark map
- [x] T035a [US4] Ponytail review diff Phase 6: parse csproj bằng `xml.etree` (stdlib), render map bằng format string đơn giản; ghi `reviews/phase-6.md`

## Phase 7: US5 – Khai báo ngôn ngữ và pack mới (P3)
- [x] T036 [P] [US5] Test pack giả `.foo` được đăng ký và index; ngôn ngữ lạ thì lỗi; đổi ngôn ngữ thì reset (làm từ Phase 2; thêm test pack chỉ có `parse`)
- [x] T037 [US5] Không làm tự detect (YAGNI: chỉ có một pack; khi không khai báo `languages` thì dùng mọi pack đã đăng ký, `check_connection` trả `languages` và `environments`). Thay vào đó: `LanguagePack.resolver` mặc định `NullResolver`, pack chỉ có `parse` đã chạy được mọi tool
- [x] T038 [US5] `docs/development.md`: mục "Adding a language pack" (protocol, versioning, test bắt buộc, quy tắc pure)
- [x] T038a [US5] Ponytail review diff Phase 7; ghi `reviews/phase-7.md`

## Phase 8: Polish
- [x] T039 [P] Cập nhật instructions của server (`create_server`) theo workflow mới
- [x] T040 [P] Cập nhật README và bảng benchmark trong `development.md`
- [x] T041 Chạy `/speckit-analyze` và `/speckit-converge`; kiểm tra `git status --ignored`
- [x] T042 Ponytail review toàn bộ feature (mức `ultra`) trên diff tổng: tìm phần trùng lặp giữa các phase và code chết sau refactor; chạy lại test và benchmark lần cuối; ghi `reviews/final.md`

**Dependencies:**
- Phase 2 chặn tất cả các story.
- US1 và US2 độc lập với nhau.
- US3 bổ sung cho US2 (T029).
- US4 cần T008.
- US5 cần T004.
- Các task có [P] trong cùng một phase chạy song song được, vì khác file.
- MVP gồm Phase 1–3, có thêm Phase 4 thì càng tốt.

## Phase 9: Convergence
- [x] T043 CRITICAL (option a: amended to 1.1.1, no lock): make Amendment A and `remotesync.py` agree (constitution + `AGENTS.md` rule 1 vs code): either amend both to drop "one lock per alias" and list the exact argv (`--no-recurse-submodules`, `-c gc.auto=0 maintenance.auto=false core.fsmonitor=false`, `core.hooksPath`) with a version bump, or add a per-alias lock in `remotesync.py`; add a test where two readers fetch the same branch at once per Constitution I (contradicts)
- [x] T044 Qualify or fix `source__callers` on hub methods (1,000+ call sites: about 1.6 s cold against "each command ≤ 100 ms"): fixed the cold cost with a `calls(name)` index plus per-generation memos of `_find_in_lineage`, `_family` and the test-path check; the 40 highest fan-in names now take 40 to 170 ms cold (was up to 500 ms), ordinary methods 3 ms; `spec.md` SC-003 states the hub bound (partial)
- [ ] T045 Measure "new remote commit visible within 5 s" against the real remote (`scripts/benchmark.py <root> --branch <branch> --fetch`; needs the user's git credentials) and record the numbers in `docs/development.md` per SC-002 (partial)
- [x] T046 [P] Add a nested-`.csproj` case to `tests/test_map.py` (a project inside another project's directory: the nearest directory owns the file) per edge case ".csproj lồng thư mục" (partial)
- [x] T047 [P] Assert that `source__callers` and `source__read_symbol(relations=true)` output contains no absolute root, url or temp path (`tests/test_callers.py`) per FR-011 / SC-006 (partial)
- [x] T048 Decide FR-012 (background warm-up and `fetch.mode=background`): removed. The persisted index makes a restart cost ~0.1 s and the full build happens once per branch, so warm-up would hide only one network round trip per process; reopen as a new requirement if the real-remote numbers from T045 exceed SC-002 (missing)
