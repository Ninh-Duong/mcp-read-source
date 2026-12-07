# Phase 9 (T044): cold cost of `source__callers` on hub methods

Ponytail review (full) of the diff: one index line and three memos.

Cause (profiled on the reference repository, 7,220 files): `calls_named` scanned the whole `calls` table (73k rows,
about 5 ms) for every method on the reverse tree, so a tree of 70 methods cost 0.4 s in SQLite alone. After the index,
the cost left is `resolve` itself: `_find_in_lineage` and `_prefer_non_test` ran again for every one of 692 to 2,100
same-named call sites, and `_family` ran 44,000 times for `base.X()` calls.

Kept
- `calls_name` index in `store.SCHEMA` (one line, no schema bump: `CREATE INDEX IF NOT EXISTS` runs on every open, so
  existing encrypted databases get it on first load). Costs 1.5 MB (15.8 to 17.3 MB), first build and gate unchanged.
- Memos in `ctx._cache` (per index generation, the cache `_lineage` already uses) for `_find_in_lineage`, `_family`
  and the test-path check. They depend only on ids and names, so output is identical; 69 tests unchanged.

Cut / not built
- A memo of `_methods_on` keyed by caller: `_pick` depends on the caller's visible namespaces, so a correct key is the
  caller's file, which rarely repeats. Not worth the risk for the remaining 40 to 170 ms.
- No new test: behaviour is unchanged and the existing callers tests (DI, gRPC, MediatR, recursion) cover resolution.

Result (cold reader per method, 40 highest fan-in names): before up to 500 ms (earlier runs saw 1.6 s), after 40 to
170 ms; the ordinary method stays at about 3 ms. SC-003 in `spec.md` now states the hub bound.
