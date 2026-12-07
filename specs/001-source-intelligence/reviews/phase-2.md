# Ponytail review: Phase 2 (language pack)

**Diff**: `languages/{base,proto}.py`, `languages/csharp/{parser,resolve,__init__}.py`, `indexer.py`, `graph.py`,
`store.py` (`entries`, `meta.languages`, `file_lang`), `server.py` (config v2, `check_connection`).

## Cut
- Cache `Graph._resolvers`: a resolver only holds `ctx`, building one per call is free. Removed.
- Unused import in `tests/test_languages.py`. Removed (`ruff --select F` is clean).
- `parse_batch` (unused after the split) and `INDEXED_SUFFIXES`: removed with the old indexer.
- Planned schema columns `files.name/blob_sha/service_id`, `calls_name`, `meta.env/source` and the benchmark
  steps for TTL/fetch/locate/callers/map: not added; each lands with the phase that reads it.
- Language auto-detection: not written. Without `languages` every registered pack runs (identical while only C#
  exists). Add detection when a second pack makes it matter.

## Kept, and why
- `LanguagePack` + `Resolver` protocol: the one real extension point the feature asks for (open-source packs),
  already used by two packs in tests (C# and a fake `.foo`).
- `entries` table instead of `methods.entry_kind/detail`: a handler of several `IRequestHandler<>` bases must
  yield one entry per base (the old SQL did); also removes `HANDLER_BASES` from `store.py`.
- `meta.languages` in `_load`'s existing version check: no second freshness check (constitution IV).
- Config validation in `_project_entry`: trust boundary.

## Results
- 31 tests pass, including the golden baseline `tests/baseline/fixture.txt` (output identical to before the split).
- Benchmark on the reference repo (7,108 files, 15.7 MB): first build 3.2 s (48.6 s once on a cold file cache),
  gate 0.5 ms, new-process gate 109 ms, forced rescan 118 ms, find_entry 3.1 ms, trace 0.4 ms, read_symbol 0.8 ms,
  symbol search 11 ms. All within the targets in `docs/development.md`.
