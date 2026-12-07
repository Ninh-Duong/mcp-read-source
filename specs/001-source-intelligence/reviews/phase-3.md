# Ponytail review: Phase 3 (code mới nhất theo env/branch)

**Diff**: `gitobjects.py`, `sources.py`, `remotesync.py` (new); `gitmeta.py`, `store.py` (gate: `_select`, `_scan` by blob sha),
`server.py` (config, `env`/`branch`, git read/search), `scripts/benchmark.py --branch`, docs, `AGENTS.md` rule 1, constitution.

## Cut
- `_Names` helper class (8 lines) that only let `bisect` index the pack name table: replaced by `bisect_left(range, key=)`.
- `blob_at` returned `(sha, content)`; nothing used the sha. Returns the content only.
- `MAX_DELTA_DEPTH` 100 -> 250: a real bug, `git repack --depth=250` produces chains deeper than 100. Recursive resolution is
  kept on purpose, with a `ponytail:` comment naming the ceiling.
- Planned and not built: a cross-process fetch lock (git locks refs itself; a lost race counts as `unreachable` and the local
  ref answers), the `background` fetch mode and the start-up warm-up (see tasks T018 and research R7), per-object-type
  readers beyond commit/tree/blob, `alternates` support.
- Kept the `fetch` result as a plain status string rather than a class; `Context.remote` carries it to the headers.

## Kept, and why
- `remotesync` hardening (fixed argv, hooks path, `gc.auto=0`, `GIT_TERMINAL_PROMPT=0`, timeout, branch/remote-name
  validation, no stderr or url in output): security boundary, required by the amended rule 1.
- Blob-sha comparison for both sources (`files.sha1` is the git blob sha): a database stays incremental when seeded from another
  branch or the working tree.
- `sources.py` (`WorkTree`/`GitTree`): two real implementations, the minimum to let `_scan`, `read` and text search be source-agnostic.

## Results
- 45 tests pass, including real-git tests: loose and packed objects with delta chains, a new pack after the first read, fetch of a new
  remote commit, TTL without git calls, `env`/`branch` selection, unreachable remote, `fetch off`, config and request validation,
  no remote url or temp path in any output.
- Reference repo (7,318 files, branch `release/ss` from git objects, fetch off): first build 4.0 s, gate 1.5 ms, new-process gate
  102 ms, forced rescan 56 ms, find_entry 3.2 ms, trace 1.4 ms, text search 1.9 s. Not measured: `ls-remote`/`fetch` against the real
  remote (needs your credentials; run `benchmark.py ... --branch release/ss --fetch` yourself).
