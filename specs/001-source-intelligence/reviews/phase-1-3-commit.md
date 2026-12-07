# Ponytail review before the Phase 1-3 commit (full)

Scope: whole uncommitted diff (languages/, gitobjects, sources, remotesync, store, server, graph, indexer, tests, benchmark).
Tools: vulture (nothing unused beyond a `__exit__` signature), ruff F/E9/B/SIM (only pre-existing style notes).

Cut / changed
- Two unrelated classes were both called `Target` (resolved call in `languages/base.py`, remote branch in
  `remotesync.py`). The remote one is now `BranchRef`.
- `_Pack.count` was an attribute used only in `__init__`; now a local.
- `ContextStore._select`: `if not in` + assignment replaced by `setdefault`.

Kept, on purpose
- `LanguagePack`/`Resolver` protocol: it is the plugin contract (feature goal) and the fake `.foo` pack tests it.
- `lru_cache` on `GitObjects.tree` (ruff B019): instances live as long as the store, cache is bounded (4096).
- `MAX_DELTA_DEPTH` recursion: documented ceiling.

Result: 45 tests pass (1 skipped); behaviour unchanged.
