# Research: các quyết định

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

| # | Quyết định | Lý do | Phương án đã loại |
|---|---|---|---|
| R1 | Freshness theo lớp: TTL 60 s → `ls-remote` → fetch một branch | Gọi lặp lại tốn ~0 ms; chỉ trả chi phí fetch khi remote thật sự đổi | Fetch mỗi lần gọi (1–3 s); chỉ đọc local (code cũ) |
| R2 | Đọc git objects bằng pure Python | Không spawn process cho mỗi lần đọc; ngoại lệ của rule 1 giữ ở mức tối thiểu | `git cat-file --batch` (thêm một lệnh git); checkout worktree tạm (plaintext trên đĩa) |
| R3 | Scan incremental theo blob sha (diff tree) | Không cần stat hay sha1 từng file; chỉ parse blob đổi | Stat toàn bộ cây |
| R4 | Render docs khi được gọi, lấy từ index | Không bao giờ cũ; không có plaintext (rule 2) | File `.md` dựng sẵn |
| R5 | Callers dùng `calls(name)` index rồi `resolve()` từng lời gọi ứng viên | Giữ nguyên tắc "không lưu edge"; mỗi lần query vài ms | Lưu edge (phải rebuild toàn bộ khi một file đổi) |
| R6 | Map path build theo suffix segment dài nhất, sau đó xét namespace | Path build (`/app/src`, `C:\agent\_work`) không bao giờ khớp path local | So đúng nguyên path |
| R7 | `fetch.mode=background` và warm-up nền: hoãn | Cần thread/process nền; `sqlite3` in-memory chỉ dùng được trong thread tạo ra nó. Làm khi benchmark thật cho thấy fetch đồng bộ là vấn đề | — |

